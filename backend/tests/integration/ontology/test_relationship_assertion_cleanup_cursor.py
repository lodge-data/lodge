"""Compound assertion cleanup cursor coverage on real PostgreSQL."""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session

from backend.core.ontology.registry.core import create_entity
from backend.core.ontology.registry.relationships import create_relationship
from backend.core.project_branches.contract_tables import MAIN_NAMESPACE_ID
from backend.models.knowledge.entities import EntityRelationship
from backend.models.knowledge.tabular_relationship_assertions import (
    TabularRelationshipAssertion,
)
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    EntityTabularContribution,
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.modules.assets import AssetKind
from backend.modules.ontology.projection.contract import start_projection_run
from backend.modules.ontology.projection.runner import DEFAULT_PROJECTION_STAGE_ORDER
from backend.modules.ontology.relationship_contributions import cleanup
from backend.modules.ontology.tabular_mapping.materialization.run_scratch import RunScratch


@pytest.mark.integration
@pytest.mark.parametrize("incremental", [False, True])
def test_compound_cursor_preserves_equal_row_keys_and_zero_uuid(
    db_session: Session,
    project,
    monkeypatch: pytest.MonkeyPatch,
    incremental: bool,
) -> None:
    monkeypatch.setattr(cleanup, "_PAGE_SIZE", 1)
    table = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Compound assertion cursor",
        pg_table_name=f"test_assertion_cursor_{uuid.uuid4().hex[:12]}",
        columns=[{"name": "id", "type": "TEXT"}],
        source_filename="rows.csv",
        row_count=3,
    )
    db_session.add(table)
    db_session.flush()
    mapping = TabularOntologyMapping(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        name="Compound assertion cursor",
        schema_fingerprint="compound-assertion-cursor",
        mapping_config={"entity_type": "account", "identity_columns": ["id"]},
    )
    db_session.add(mapping)
    db_session.flush()
    projector_id = f"tabular_relationship_join:{mapping.id}"
    run = TabularOntologyMaterializationRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        mapping_id=mapping.id,
        schema_fingerprint=mapping.schema_fingerprint,
        status="running",
    )
    db_session.add(run)
    db_session.flush()
    _projection_run, envelope = start_projection_run(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind=AssetKind.DATATABLE,
        source_asset_id=table.id,
        trigger_kind="manual",
        projector_id=projector_id,
        write_scope=projector_id,
        metadata={"projection_stage_order": list(DEFAULT_PROJECTION_STAGE_ORDER)},
        stage_statuses={stage: {"status": "skipped"} for stage in DEFAULT_PROJECTION_STAGE_ORDER},
    )
    source = create_entity(
        db_session, project.id, "account", "Cursor source", projection_envelope=envelope
    )
    target = create_entity(
        db_session, project.id, "account", "Cursor target", projection_envelope=envelope
    )
    relationship = create_relationship(
        db_session,
        project.id,
        source.id,
        target.id,
        "cursor_support",
        projection_envelope=envelope,
    )
    relationship_id = relationship.id
    contribution_ids = [uuid.UUID(int=value) for value in (101, 102, 103)]
    row_keys = ["same-row", "same-row", "subsequent-row"]
    contributions = [
        EntityTabularContribution(
            id=contribution_id,
            tenant_id=project.tenant_id,
            project_id=project.id,
            datatable_id=table.id,
            mapping_id=mapping.id,
            materialization_run_id=run.id,
            entity_id=source.id,
            row_key=row_key,
            source_columns={},
            identity_values={"id": str(index)},
            projection_run_id=envelope.run_id,
        )
        for index, (contribution_id, row_key) in enumerate(
            zip(contribution_ids, row_keys, strict=True)
        )
    ]
    db_session.add_all(contributions)
    db_session.flush()
    assertion_ids = [uuid.UUID(int=10), uuid.UUID(int=20), uuid.UUID(int=0)]
    db_session.add_all(
        [
            TabularRelationshipAssertion(
                branch_scope_id=MAIN_NAMESPACE_ID,
                assertion_id=assertion_id,
                evidence_id=uuid.uuid4(),
                contribution_key=f"cursor-{index}",
                entity_tabular_contribution_id=contribution.id,
                relationship_id=relationship.id,
                source_columns=["id"],
            )
            for index, (contribution, assertion_id) in enumerate(
                zip(contributions, assertion_ids, strict=True)
            )
        ]
    )
    db_session.flush()
    scratch = RunScratch(db_session, run_id=run.id)
    from backend.modules.ontology.tabular_mapping.materialization.affected_scope import (
        KIND_AFFECTED_ROW_KEY,
        AffectedRowScope,
    )

    scope = AffectedRowScope(run.id, scratch.generation) if incremental else None
    if incremental:
        scratch.write_keys(KIND_AFFECTED_ROW_KEY, {"same-row": False})
    pages: list[tuple[int, int, int]] = []
    checkpoints = 0

    def checkpoint() -> None:
        nonlocal checkpoints
        checkpoints += 1
        db_session.commit()

    deleted = cleanup.delete_stale_relationship_contributions_using_active_key_table(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        projector_id=projector_id,
        write_scope=projector_id,
        active_key_run_id=run.id,
        active_key_generation=scratch.generation,
        active_assertion_run_id=run.id,
        checkpoint=checkpoint,
        page_observer=lambda *counts: pages.append(counts),
        affected_scope=scope,
    )

    if incremental:
        assert deleted == (2, 0)
        db_session.expire_all()
        assert db_session.get(EntityRelationship, relationship_id) is not None
        assert (
            db_session.get(TabularRelationshipAssertion, (MAIN_NAMESPACE_ID, assertion_ids[2]))
            is not None
        )
        return
    assert deleted == (3, 1)
    assert [page[0] for page in pages] == [1, 1, 1, 0]
    assert checkpoints == 3
    db_session.expire_all()
    assert db_session.get(EntityRelationship, relationship_id) is None
    assert all(
        db_session.get(TabularRelationshipAssertion, (MAIN_NAMESPACE_ID, assertion_id)) is None
        for assertion_id in assertion_ids
    )
