"""Mapping-scoped purge preserves graph objects supported elsewhere."""

from __future__ import annotations

from sqlmodel import Session

from backend.core.ontology.purge.mapping import purge_tabular_mapping_outputs
from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.ontology_relationship_contributions import (
    OntologyRelationshipContribution,
)
from backend.models.projects.projects import Project
from backend.models.tables.tabular_ontology import (
    EntityTabularContribution,
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.models.tables.tabular_ontology_purge import (
    TabularOntologyMappingPurgeRun,
)
from backend.models.tables.tabular_timeseries_sources import (
    EntityTimeSeriesPropertyDefinition,
    EntityTimeSeriesSourceRef,
    EntityTimeSeriesSourceRefCoverage,
)
from backend.modules.ontology.projection_registry.deterministic_relationships import (
    tabular_relationship_projector_id,
)
from backend.modules.ontology.tabular_mapping.purge_runs import (
    enqueue_mapping_purge_run,
    request_mapping_purge_cancellation,
)
from backend.tests.integration.tabular.tabular_ontology_materialization_helpers import (
    _columns,
    _datatable,
    _mapping,
)


def _run(
    session: Session,
    mapping: TabularOntologyMapping,
) -> TabularOntologyMaterializationRun:
    run = TabularOntologyMaterializationRun(
        tenant_id=mapping.tenant_id,
        project_id=mapping.project_id,
        datatable_id=mapping.datatable_id,
        mapping_id=mapping.id,
        schema_fingerprint=mapping.schema_fingerprint,
        status="completed",
    )
    session.add(run)
    session.flush()
    return run


def _contribution(
    session: Session,
    *,
    mapping: TabularOntologyMapping,
    run: TabularOntologyMaterializationRun,
    row_key: str,
    entity: Entity | None = None,
    relationship: EntityRelationship | None = None,
) -> EntityTabularContribution:
    row = EntityTabularContribution(
        tenant_id=mapping.tenant_id,
        project_id=mapping.project_id,
        datatable_id=mapping.datatable_id,
        mapping_id=mapping.id,
        materialization_run_id=run.id,
        entity_id=entity.id if entity else None,
        relationship_id=relationship.id if relationship else None,
        row_key=row_key,
        source_columns={},
        identity_values={},
    )
    session.add(row)
    return row


def test_mapping_purge_archives_only_outputs_without_other_support(
    db_session: Session,
    project: Project,
) -> None:
    table = _datatable(
        db_session,
        project,
        name="Roster",
        columns=_columns("id", "name"),
    )
    retired = _mapping(
        db_session,
        table,
        entity_type="person",
        identity_columns=["name"],
        name_column="name",
        version=1,
    )
    replacement = _mapping(
        db_session,
        table,
        entity_type="person",
        identity_columns=["id"],
        name_column="name",
        version=2,
    )
    retired.status = "retired"
    db_session.add(retired)
    old_run = _run(db_session, retired)
    new_run = _run(db_session, replacement)

    obsolete = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="Obsolete Coach",
        source_mapping_id=retired.id,
    )
    shared = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="Shared Coach",
        source_mapping_id=retired.id,
        source_identity_key="old-shared",
        properties={
            "_tabular": {
                "mapping_id": str(retired.id),
                "row_key": "old-shared",
            }
        },
    )
    team = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="basketball_team",
        canonical_name="Wisconsin",
        source_mapping_id=replacement.id,
    )
    db_session.add_all([obsolete, shared, team])
    db_session.flush()
    edge = EntityRelationship(
        tenant_id=project.tenant_id,
        project_id=project.id,
        from_entity_id=obsolete.id,
        to_entity_id=team.id,
        relationship_type="coaches_team",
        projector_id=tabular_relationship_projector_id(retired.id),
    )
    shared_edge = EntityRelationship(
        tenant_id=project.tenant_id,
        project_id=project.id,
        from_entity_id=shared.id,
        to_entity_id=team.id,
        relationship_type="coaches_team",
        projector_id=tabular_relationship_projector_id(retired.id),
    )
    db_session.add_all([edge, shared_edge])
    db_session.flush()
    db_session.add(
        OntologyRelationshipContribution(
            tenant_id=project.tenant_id,
            project_id=project.id,
            source_asset_kind="datatable",
            source_asset_id=table.id,
            contribution_key="new-shared-edge",
            relationship_type="coaches_team",
            from_entity_id=shared.id,
            to_entity_id=team.id,
            relationship_id=shared_edge.id,
            projector_id=tabular_relationship_projector_id(replacement.id),
            write_scope=tabular_relationship_projector_id(replacement.id),
        )
    )
    _contribution(
        db_session,
        mapping=retired,
        run=old_run,
        row_key="old-obsolete",
        entity=obsolete,
    )
    _contribution(
        db_session,
        mapping=retired,
        run=old_run,
        row_key="old-shared",
        entity=shared,
    )
    _contribution(
        db_session,
        mapping=replacement,
        run=new_run,
        row_key="new-shared",
        entity=shared,
    )
    definition = EntityTimeSeriesPropertyDefinition(
        tenant_id=project.tenant_id,
        project_id=project.id,
        mapping_id=retired.id,
        definition_fingerprint="f" * 64,
        property_name="points",
        timestamp_column="recorded_at",
        value_column="points",
        value_type="number",
    )
    source_ref = EntityTimeSeriesSourceRef(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_id=obsolete.id,
        mapping_id=retired.id,
        datatable_id=table.id,
        definition_fingerprint="f" * 64,
        identity_filter_key="obsolete",
        identity_filter={"name": "Obsolete Coach"},
    )
    coverage = EntityTimeSeriesSourceRefCoverage(
        tenant_id=project.tenant_id,
        project_id=project.id,
        mapping_id=retired.id,
        materialization_run_id=old_run.id,
        definition_fingerprint="f" * 64,
        source_count=1,
        definition_count=1,
    )
    db_session.add_all([definition, source_ref, coverage])
    db_session.commit()
    obsolete_id = obsolete.id
    shared_id = shared.id
    team_id = team.id
    edge_id = edge.id
    shared_edge_id = shared_edge.id
    retired_id = retired.id
    definition_id = definition.id
    source_ref_id = source_ref.id
    coverage_id = coverage.id

    preview = purge_tabular_mapping_outputs(
        db_session,
        mapping=retired,
        tenant_id=project.tenant_id,
        actor_id=None,
        dry_run=True,
    )
    assert preview.entities_archived == 1
    assert preview.relationships_deleted == 1
    assert preview.time_series_refs == 3
    assert db_session.get(Entity, obsolete_id).archived_at is None  # type: ignore[union-attr]

    result = purge_tabular_mapping_outputs(
        db_session,
        mapping=retired,
        tenant_id=project.tenant_id,
        actor_id=None,
        dry_run=False,
    )
    db_session.commit()
    db_session.expire_all()

    assert result == preview
    assert db_session.get(Entity, obsolete_id).archived_at is not None  # type: ignore[union-attr]
    assert db_session.get(Entity, shared_id).archived_at is None  # type: ignore[union-attr]
    surviving_shared = db_session.get(Entity, shared_id)
    assert surviving_shared is not None
    assert surviving_shared.source_mapping_id == replacement.id
    assert surviving_shared.source_identity_key == "new-shared"
    assert surviving_shared.properties["_tabular"]["mapping_id"] == str(replacement.id)
    assert db_session.get(Entity, team_id).archived_at is None  # type: ignore[union-attr]
    assert db_session.get(EntityRelationship, edge_id) is None
    surviving_edge = db_session.get(EntityRelationship, shared_edge_id)
    assert surviving_edge is not None
    assert surviving_edge.projector_id == tabular_relationship_projector_id(replacement.id)
    assert db_session.get(TabularOntologyMapping, retired_id).status == "purged"  # type: ignore[union-attr]
    assert db_session.get(EntityTimeSeriesPropertyDefinition, definition_id) is None
    assert db_session.get(EntityTimeSeriesSourceRef, source_ref_id) is None
    assert db_session.get(EntityTimeSeriesSourceRefCoverage, coverage_id) is None


def test_purge_run_requires_retirement_and_exact_name_confirmation(
    db_session: Session,
    project: Project,
) -> None:
    table = _datatable(
        db_session,
        project,
        name="Roster",
        columns=_columns("id", "name"),
    )
    mapping = _mapping(
        db_session,
        table,
        entity_type="person",
        identity_columns=["id"],
        name_column="name",
    )

    try:
        enqueue_mapping_purge_run(
            db_session,
            mapping=mapping,
            tenant_id=project.tenant_id,
            actor_id=None,
            dry_run=True,
        )
    except ValueError as exc:
        assert "Retire" in str(exc)
    else:
        raise AssertionError("active mapping purge preview was accepted")

    mapping.status = "retired"
    db_session.add(mapping)
    db_session.flush()
    try:
        enqueue_mapping_purge_run(
            db_session,
            mapping=mapping,
            tenant_id=project.tenant_id,
            actor_id=None,
            dry_run=False,
            confirm_mapping_name="wrong",
        )
    except ValueError as exc:
        assert mapping.name in str(exc)
    else:
        raise AssertionError("wrong confirmation was accepted")

    preview = TabularOntologyMappingPurgeRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        mapping_id=mapping.id,
        datatable_id=mapping.datatable_id,
        mapping_name=mapping.name,
        dry_run=True,
        status="completed",
        stage="completed",
        completed_at=utcnow(),
    )
    db_session.add(preview)
    db_session.flush()
    run = enqueue_mapping_purge_run(
        db_session,
        mapping=mapping,
        tenant_id=project.tenant_id,
        actor_id=None,
        dry_run=False,
        confirm_mapping_name=mapping.name,
        preview_run_id=preview.id,
    )
    request_mapping_purge_cancellation(db_session, run=run, actor_id=None)
    assert run.status == "cancelled"
    assert run.cancel_requested_at is not None
    assert run.preview_run_id == preview.id


def test_destructive_purge_rejects_outputs_changed_after_preview(
    db_session: Session,
    project: Project,
) -> None:
    table = _datatable(
        db_session,
        project,
        name="Roster",
        columns=_columns("id", "name"),
    )
    mapping = _mapping(
        db_session,
        table,
        entity_type="person",
        identity_columns=["id"],
        name_column="name",
    )
    mapping.status = "retired"
    db_session.add(mapping)
    db_session.flush()
    preview = TabularOntologyMappingPurgeRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        mapping_id=mapping.id,
        datatable_id=mapping.datatable_id,
        mapping_name=mapping.name,
        dry_run=True,
        status="completed",
        stage="completed",
        completed_at=utcnow(),
    )
    db_session.add(preview)
    db_session.flush()
    _run(db_session, mapping)
    db_session.flush()

    try:
        enqueue_mapping_purge_run(
            db_session,
            mapping=mapping,
            tenant_id=project.tenant_id,
            actor_id=None,
            dry_run=False,
            confirm_mapping_name=mapping.name,
            preview_run_id=preview.id,
        )
    except ValueError as exc:
        assert "changed after this preview" in str(exc)
    else:
        raise AssertionError("stale purge preview was accepted")
