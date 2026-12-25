"""Real-Postgres coverage for checkpointed stale relationship cleanup."""

from __future__ import annotations

import time
import uuid

import pytest
from sqlalchemy import event, text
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
from backend.modules.ontology.relationship_contributions.cleanup import (
    delete_stale_relationship_contributions_using_active_key_table,
)
from backend.modules.ontology.tabular_mapping.materialization.run_scratch import RunScratch


@pytest.mark.integration
@pytest.mark.parametrize("delete_all", [False, True])
def test_stale_cleanup_survives_real_commit_between_two_pages(
    db_session: Session,
    project,
    delete_all: bool,
) -> None:
    table = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Checkpoint cleanup source",
        pg_table_name=f"test_checkpoint_cleanup_{uuid.uuid4().hex[:12]}",
        columns=[{"name": "id", "type": "TEXT"}],
        source_filename="rows.csv",
        row_count=5_001,
    )
    db_session.add(table)
    db_session.flush()
    mapping = TabularOntologyMapping(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        name="Checkpoint cleanup mapping",
        schema_fingerprint="checkpoint-cleanup",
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
    source_asset_id = table.id
    now = "2026-01-01T00:00:00+00:00"
    db_session.execute(
        text(
            """
            INSERT INTO ontology_relationship_contributions (
                id, tenant_id, project_id, project_branch_id,
                source_asset_kind, source_asset_id, contribution_key,
                relationship_type, relationship_properties, evidence_locator,
                evidence_summary, from_entity_id, to_entity_id, relationship_id,
                status, projection_run_id, output_locator, projector_id,
                write_scope, confidence, review_status, polarity,
                created_at, updated_at
            )
            VALUES (
                :id, :tenant_id, :project_id, NULL, 'datatable', :source_asset_id,
                :contribution_key, 'knows', '{}'::jsonb, NULL, NULL, NULL, NULL,
                NULL, 'active', NULL, NULL, :projector_id, :write_scope,
                NULL, 'accepted', 'asserted', :created_at, :updated_at
            )
            """
        ),
        [
            {
                "id": uuid.uuid4(),
                "tenant_id": project.tenant_id,
                "project_id": project.id,
                "source_asset_id": source_asset_id,
                "contribution_key": f"checkpoint-{index}",
                "projector_id": projector_id,
                "write_scope": projector_id,
                "created_at": now,
                "updated_at": now,
            }
            for index in range(5_001)
        ],
    )
    scratch = RunScratch(db_session, run_id=run.id)
    if delete_all:
        scratch.write_keys("relationship_key", {"checkpoint-0": False})
    statements: list[str] = []

    def capture(_connection, _cursor, statement, _parameters, _context, _executemany) -> None:
        statements.append(statement)

    bind = db_session.get_bind()
    event.listen(bind, "before_cursor_execute", capture)
    checkpoints = 0
    started = time.perf_counter()
    try:

        def checkpoint() -> None:
            nonlocal checkpoints
            checkpoints += 1
            db_session.commit()

        deleted = delete_stale_relationship_contributions_using_active_key_table(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            projector_id=projector_id,
            write_scope=projector_id,
            active_key_run_id=run.id,
            active_key_generation=scratch.generation,
            checkpoint=checkpoint,
            delete_all_in_scope=delete_all,
        )
    finally:
        event.remove(bind, "before_cursor_execute", capture)
    elapsed = time.perf_counter() - started

    assert deleted == (5_001, 0)
    assert checkpoints == 2
    assert not any("CREATE TEMPORARY TABLE" in statement for statement in statements)
    assert len(statements) < 40
    assert elapsed < 10


@pytest.mark.integration
@pytest.mark.parametrize("page_size", [1, 5000])
@pytest.mark.parametrize("other_mapping", [False, True])
@pytest.mark.parametrize("delete_all", [False, True])
def test_stale_assertion_does_not_delete_supported_relationship(
    db_session: Session,
    project,
    monkeypatch: pytest.MonkeyPatch,
    page_size: int,
    other_mapping: bool,
    delete_all: bool,
) -> None:
    from backend.modules.ontology.relationship_contributions import cleanup

    monkeypatch.setattr(cleanup, "_PAGE_SIZE", page_size)
    table = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Assertion support cleanup source",
        pg_table_name=f"test_assertion_cleanup_{uuid.uuid4().hex[:12]}",
        columns=[{"name": "id", "type": "TEXT"}],
        source_filename="rows.csv",
        row_count=1,
    )
    db_session.add(table)
    db_session.flush()
    mapping = TabularOntologyMapping(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        name="Assertion support cleanup mapping",
        schema_fingerprint="assertion-support-cleanup",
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
        db_session,
        project.id,
        "account",
        "Supported source",
        projection_envelope=envelope,
    )
    target = create_entity(
        db_session,
        project.id,
        "account",
        "Supported target",
        projection_envelope=envelope,
    )
    relationship = create_relationship(
        db_session,
        project.id,
        source.id,
        target.id,
        "supported",
        projection_envelope=envelope,
    )
    source_row = EntityTabularContribution(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        mapping_id=mapping.id,
        materialization_run_id=run.id,
        entity_id=source.id,
        row_key="source-row",
        source_columns={},
        identity_values={"id": "source"},
        projection_run_id=envelope.run_id,
    )
    db_session.add(source_row)
    db_session.flush()
    active_source_row = source_row
    if other_mapping:
        supporting_mapping = TabularOntologyMapping(
            **{**mapping.model_dump(), "id": uuid.uuid4(), "version": 2}
        )
        db_session.add(supporting_mapping)
        db_session.flush()
        active_source_row = EntityTabularContribution(
            **{**source_row.model_dump(), "id": uuid.uuid4(), "mapping_id": supporting_mapping.id}
        )
        db_session.add(active_source_row)
        db_session.flush()
    # The first page contains only retained evidence. Cleanup must still advance.
    active_assertion_id = uuid.UUID(int=1)
    stale_assertion_id = uuid.UUID(int=2)
    db_session.add_all(
        [
            TabularRelationshipAssertion(
                branch_scope_id=MAIN_NAMESPACE_ID,
                assertion_id=active_assertion_id,
                evidence_id=uuid.uuid4(),
                contribution_key="active-support",
                entity_tabular_contribution_id=active_source_row.id,
                relationship_id=relationship.id,
                source_columns=["id"],
            ),
            TabularRelationshipAssertion(
                branch_scope_id=MAIN_NAMESPACE_ID,
                assertion_id=stale_assertion_id,
                evidence_id=uuid.uuid4(),
                contribution_key="stale-support",
                entity_tabular_contribution_id=source_row.id,
                relationship_id=relationship.id,
                source_columns=["id"],
            ),
        ]
    )
    db_session.flush()
    scratch = RunScratch(db_session, run_id=run.id)
    if not other_mapping:
        scratch.write_keys("assertion_id", {str(active_assertion_id): False})
    pages = []
    relationship_id = relationship.id
    deleted = delete_stale_relationship_contributions_using_active_key_table(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        projector_id=projector_id,
        write_scope=projector_id,
        active_key_run_id=run.id,
        active_key_generation=scratch.generation,
        active_assertion_run_id=run.id,
        page_observer=lambda *counts: pages.append(counts),
        delete_all_in_scope=delete_all,
    )

    removes_support = delete_all and not other_mapping
    assert deleted == (2 if removes_support else 1, 1 if removes_support else 0)
    assert sum(page[0] for page in pages) == (1 if other_mapping else 2)
    assert sum(page[1] for page in pages) == (2 if removes_support else 1)
    if page_size == 1 and not other_mapping and not delete_all:
        assert pages[0] == (1, 0, 0)
    db_session.expire_all()
    assert (db_session.get(EntityRelationship, relationship_id) is None) == removes_support
    assert (
        db_session.get(
            TabularRelationshipAssertion,
            (MAIN_NAMESPACE_ID, active_assertion_id),
        )
        is None
    ) == removes_support
    assert (
        db_session.get(
            TabularRelationshipAssertion,
            (MAIN_NAMESPACE_ID, stale_assertion_id),
        )
        is None
    )


@pytest.mark.integration
def test_single_source_assertions_continue_beyond_a_full_page(
    db_session: Session,
    project,
) -> None:
    table = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="High fanout assertion cleanup",
        pg_table_name=f"test_assertion_fanout_{uuid.uuid4().hex[:12]}",
        columns=[{"name": "id", "type": "TEXT"}],
        source_filename="rows.csv",
        row_count=1,
    )
    db_session.add(table)
    db_session.flush()
    mapping = TabularOntologyMapping(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        name="High fanout assertion cleanup",
        schema_fingerprint="assertion-fanout-cleanup",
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
        db_session,
        project.id,
        "account",
        "Fanout source",
        projection_envelope=envelope,
    )
    target = create_entity(
        db_session,
        project.id,
        "account",
        "Fanout target",
        projection_envelope=envelope,
    )
    relationship = create_relationship(
        db_session,
        project.id,
        source.id,
        target.id,
        "supported",
        projection_envelope=envelope,
    )
    source_row = EntityTabularContribution(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        mapping_id=mapping.id,
        materialization_run_id=run.id,
        entity_id=source.id,
        row_key="one-source-row",
        source_columns={},
        identity_values={"id": "source"},
        projection_run_id=envelope.run_id,
    )
    db_session.add(source_row)
    db_session.flush()
    active_assertion_id = uuid.UUID(int=1)
    assertion_ids = [uuid.UUID(int=index) for index in range(1, 5_002)]
    db_session.execute(
        TabularRelationshipAssertion.__table__.insert(),
        [
            {
                "branch_scope_id": MAIN_NAMESPACE_ID,
                "assertion_id": assertion_id,
                "evidence_id": uuid.uuid4(),
                "contribution_key": f"fanout-{assertion_id}",
                "entity_tabular_contribution_id": source_row.id,
                "relationship_id": relationship.id,
                "source_columns": ["id"],
            }
            for assertion_id in assertion_ids
        ],
    )
    scratch = RunScratch(db_session, run_id=run.id)
    scratch.write_keys("assertion_id", {str(active_assertion_id): False})
    pages: list[tuple[int, int, int]] = []
    checkpoints = 0

    def checkpoint() -> None:
        nonlocal checkpoints
        checkpoints += 1
        db_session.commit()

    started = time.perf_counter()
    deleted = delete_stale_relationship_contributions_using_active_key_table(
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
    )
    elapsed = time.perf_counter() - started

    assert deleted == (5_000, 0)
    assert sum(page[0] for page in pages) == 5_001
    assert checkpoints == 2
    assert elapsed < 10
    db_session.expire_all()
    assert db_session.get(EntityRelationship, relationship.id) is not None
    assert (
        db_session.get(
            TabularRelationshipAssertion,
            (MAIN_NAMESPACE_ID, active_assertion_id),
        )
        is not None
    )
