"""Per-mapping missing_source_row_policy validation and stale cleanup behavior."""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session, select

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    EntityTabularContribution,
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.modules.assets import AssetKind
from backend.modules.ontology.projection.contract import (
    AssetSelection,
    ProjectionEnvelope,
)
from backend.modules.ontology.tabular_mapping.common import (
    MappingValidation,
    MappingValidationError,
)
from backend.modules.ontology.tabular_mapping.materialization.cleanup import (
    cleanup_stale_materialized_outputs,
)
from backend.modules.ontology.tabular_mapping.materialization.existing_contributions import (
    ExistingContributionCache,
    lookup_existing_contributions,
)
from backend.modules.ontology.tabular_mapping.materialization.state import MaterializedRows
from backend.modules.ontology.tabular_mapping.validation.fields import (
    MISSING_SOURCE_ROW_POLICY_ARCHIVE,
    MISSING_SOURCE_ROW_POLICY_KEEP,
    normalize_missing_source_row_policy,
)


def test_normalize_missing_source_row_policy_defaults_and_rejects_invalid() -> None:
    assert normalize_missing_source_row_policy(None) == MISSING_SOURCE_ROW_POLICY_ARCHIVE
    assert normalize_missing_source_row_policy({}) == MISSING_SOURCE_ROW_POLICY_ARCHIVE
    assert (
        normalize_missing_source_row_policy({"missing_source_row_policy": "archive"})
        == MISSING_SOURCE_ROW_POLICY_ARCHIVE
    )
    assert (
        normalize_missing_source_row_policy({"missing_source_row_policy": " KEEP "})
        == MISSING_SOURCE_ROW_POLICY_KEEP
    )
    with pytest.raises(MappingValidationError, match="missing_source_row_policy"):
        normalize_missing_source_row_policy({"missing_source_row_policy": "delete"})
    with pytest.raises(MappingValidationError, match="missing_source_row_policy"):
        normalize_missing_source_row_policy({"missing_source_row_policy": True})


def _seed_two_row_mapping(
    db_session: Session, project: Project, *, policy: str | None
) -> tuple[DataTable, TabularOntologyMapping, TabularOntologyMaterializationRun, Entity, Entity]:
    datatable = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Roster",
        pg_table_name=f"data_roster_{uuid.uuid4().hex[:8]}",
        columns=[{"name": "player_id", "type": "text"}, {"name": "stage", "type": "text"}],
        row_count=2,
    )
    db_session.add(datatable)
    db_session.flush()
    config: dict[str, object] = {
        "entity_type": "player",
        "identity_columns": ["player_id"],
        "property_mappings": [{"property": "stage", "column": "stage", "type": "string"}],
    }
    if policy is not None:
        config["missing_source_row_policy"] = policy
    mapping = TabularOntologyMapping(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=datatable.id,
        version=1,
        status="active",
        name="Players",
        schema_fingerprint="fp-1",
        mapping_config=config,
    )
    db_session.add(mapping)
    db_session.flush()
    prior_run = TabularOntologyMaterializationRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=datatable.id,
        mapping_id=mapping.id,
        schema_fingerprint="fp-1",
        status="completed",
    )
    db_session.add(prior_run)
    db_session.flush()
    kept_entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="player",
        canonical_name="Present Player",
        properties={"stage": "Active"},
        source_asset_kind=AssetKind.DATATABLE.value,
        source_asset_id=datatable.id,
        source_mapping_id=mapping.id,
    )
    removed_entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="player",
        canonical_name="Removed Player",
        properties={"stage": "Prospect"},
        source_asset_kind=AssetKind.DATATABLE.value,
        source_asset_id=datatable.id,
        source_mapping_id=mapping.id,
    )
    db_session.add_all([kept_entity, removed_entity])
    db_session.flush()
    db_session.add_all(
        [
            EntityTabularContribution(
                tenant_id=project.tenant_id,
                project_id=project.id,
                datatable_id=datatable.id,
                mapping_id=mapping.id,
                materialization_run_id=prior_run.id,
                entity_id=kept_entity.id,
                row_key="p-1",
            ),
            EntityTabularContribution(
                tenant_id=project.tenant_id,
                project_id=project.id,
                datatable_id=datatable.id,
                mapping_id=mapping.id,
                materialization_run_id=prior_run.id,
                entity_id=removed_entity.id,
                row_key="p-2",
            ),
        ]
    )
    db_session.commit()
    return datatable, mapping, prior_run, kept_entity, removed_entity


def _run_cleanup(
    db_session: Session,
    *,
    project: Project,
    datatable: DataTable,
    mapping: TabularOntologyMapping,
    present_entity: Entity,
) -> TabularOntologyMaterializationRun:
    run = TabularOntologyMaterializationRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=datatable.id,
        mapping_id=mapping.id,
        schema_fingerprint="fp-1",
        status="running",
    )
    db_session.add(run)
    db_session.flush()
    # Mark only present_entity's contribution as updated by this run; p-2 vanished.
    contrib = db_session.exec(
        select(EntityTabularContribution).where(
            EntityTabularContribution.mapping_id == mapping.id,
            EntityTabularContribution.row_key == "p-1",
        )
    ).one()
    contrib.materialization_run_id = run.id
    db_session.add(contrib)
    db_session.flush()

    initial = lookup_existing_contributions(
        db_session,
        datatable_id=datatable.id,
        entity_types={"player"},
        tenant_id=project.tenant_id,
        project_id=project.id,
    )
    existing = ExistingContributionCache(
        db_session,
        datatable_id=datatable.id,
        entity_types={"player"},
        tenant_id=project.tenant_id,
        project_id=project.id,
        initial=initial,
        release_windows=False,
    )
    row_result = MaterializedRows(
        seen_entity_keys={"p-1"},
        materialized_entities=[(present_entity.id, {"stage": "Active"})],
        entity_count=1,
    )
    validation = MappingValidation(
        entity_type="player",
        identity_columns=["player_id"],
        name_column=None,
        property_mappings=[{"property": "stage", "column": "stage", "type": "string"}],
        relationship_mappings=[],
    )
    envelope = ProjectionEnvelope(
        projector_id=f"tabular:{mapping.id}",
        run_id=run.id,
        project_id=project.id,
        tenant_id=project.tenant_id,
        source=AssetSelection(asset_kind=AssetKind.DATATABLE, asset_id=datatable.id),
        write_scope=f"tabular:{mapping.id}",
        project_branch_id=None,
    )
    # A cleanup that rewrites a kept record stamps the run that did it.
    db_session.add(
        OntologyProjectionRun(
            id=run.id,
            tenant_id=project.tenant_id,
            project_id=project.id,
            source_asset_kind=AssetKind.DATATABLE.value,
            source_asset_id=datatable.id,
            projector_id=envelope.projector_id,
            write_scope=envelope.write_scope,
        )
    )
    db_session.flush()
    cleanup_stale_materialized_outputs(
        db_session,
        mapping=mapping,
        datatable=datatable,
        validation=validation,
        tenant_id=project.tenant_id,
        datatable_had_prior_tabular_contributions=True,
        existing=existing,
        row_result=row_result,
        relationship_ledger_mode="row",
        relationship_projection_envelope=envelope,
        run=run,
    )
    run.status = "completed"
    db_session.add(run)
    db_session.commit()
    return run


def test_keep_policy_retains_removed_rows_and_switching_back_archives_them(
    db_session: Session,
    project: Project,
) -> None:
    datatable, mapping, _prior, present_entity, removed_entity = _seed_two_row_mapping(
        db_session, project, policy="keep"
    )

    _run_cleanup(
        db_session,
        project=project,
        datatable=datatable,
        mapping=mapping,
        present_entity=present_entity,
    )
    db_session.refresh(removed_entity)
    assert removed_entity.archived_at is None
    assert removed_entity.properties == {"stage": "Prospect"}
    retained_contrib = db_session.exec(
        select(EntityTabularContribution).where(
            EntityTabularContribution.mapping_id == mapping.id,
            EntityTabularContribution.row_key == "p-2",
        )
    ).one_or_none()
    assert retained_contrib is not None

    # Switching back to archive archives the previously vanished row on the next run.
    mapping.mapping_config = {**mapping.mapping_config, "missing_source_row_policy": "archive"}
    db_session.add(mapping)
    db_session.commit()

    _run_cleanup(
        db_session,
        project=project,
        datatable=datatable,
        mapping=mapping,
        present_entity=present_entity,
    )
    db_session.refresh(removed_entity)
    assert removed_entity.archived_at is not None
    gone_contrib = db_session.exec(
        select(EntityTabularContribution).where(
            EntityTabularContribution.mapping_id == mapping.id,
            EntityTabularContribution.row_key == "p-2",
        )
    ).one_or_none()
    assert gone_contrib is None
