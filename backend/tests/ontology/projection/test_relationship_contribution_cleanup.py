"""Coverage for relationship contribution stale cleanup helpers."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import event, text
from sqlmodel import Session, select

from backend.core.ontology.branch_scope import project_branch_scope
from backend.core.ontology.registry.core import create_entity
from backend.core.ontology.registry.relationships import create_relationship
from backend.core.project_branches.contract_tables import MAIN_NAMESPACE_ID
from backend.models.knowledge.entities import EntityRelationship
from backend.models.knowledge.ontology_relationship_contributions import (
    OntologyRelationshipContribution,
)
from backend.models.knowledge.tabular_relationship_assertions import (
    TabularRelationshipAssertion,
)
from backend.models.project_branches import ProjectBranch, ProjectBranchChange
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    EntityTabularContribution,
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.modules.assets import AssetKind
from backend.modules.ontology.projection.contract import start_projection_run
from backend.modules.ontology.projection.runner import DEFAULT_PROJECTION_STAGE_ORDER
from backend.modules.ontology.relationship_contributions.service import (
    create_relationship_contribution_active_key_table,
    delete_stale_relationship_contributions_using_active_key_table,
    drop_relationship_contribution_active_key_table,
    stage_relationship_contribution_active_keys,
    upsert_relationship_contribution,
)
from backend.modules.ontology.tabular_mapping.materialization.run_scratch import (
    KIND_ASSERTION_ID,
    RunScratch,
)
from backend.modules.project_branches.branches import record_branch_change


@pytest.mark.integration
def test_staged_stale_cleanup_matches_orphan_edge_semantics(
    db_session: Session,
    project: Project,
) -> None:
    first_envelope = _projection_envelope(
        db_session,
        project=project,
        projector_id="tabular_relationship_join:first",
    )
    source = create_entity(
        db_session,
        project.id,
        "account",
        "Acme",
        projection_envelope=first_envelope,
    )
    target = create_entity(
        db_session,
        project.id,
        "account",
        "Globex",
        projection_envelope=first_envelope,
    )
    relationship = create_relationship(
        db_session,
        project.id,
        source.id,
        target.id,
        "knows",
        projection_envelope=first_envelope,
    )
    first_contribution = upsert_relationship_contribution(
        db_session,
        project_id=project.id,
        relationship=relationship,
        contribution_key="first",
        relationship_type="knows",
        from_entity_id=source.id,
        to_entity_id=target.id,
        projection_envelope=first_envelope,
    )
    second_envelope = _projection_envelope(
        db_session,
        project=project,
        projector_id="tabular_relationship_join:second",
    )
    second_contribution = upsert_relationship_contribution(
        db_session,
        project_id=project.id,
        relationship=relationship,
        contribution_key="second",
        relationship_type="knows",
        from_entity_id=source.id,
        to_entity_id=target.id,
        projection_envelope=second_envelope,
    )
    db_session.flush()
    first_contribution_id = first_contribution.id
    second_contribution_id = second_contribution.id
    relationship_id = relationship.id

    deleted_contributions, deleted_edges = _staged_cleanup(
        db_session,
        project=project,
        projector_id=first_envelope.projector_id,
        write_scope=first_envelope.write_scope,
        active_keys=["first"],
    )

    assert deleted_contributions == 0
    assert deleted_edges == 0
    assert db_session.get(OntologyRelationshipContribution, first_contribution_id) is not None
    assert db_session.get(EntityRelationship, relationship_id) is not None

    deleted_contributions, deleted_edges = _staged_cleanup(
        db_session,
        project=project,
        projector_id=first_envelope.projector_id,
        write_scope=first_envelope.write_scope,
        active_keys=[],
    )

    assert deleted_contributions == 1
    assert deleted_edges == 0
    db_session.expire_all()
    assert db_session.get(OntologyRelationshipContribution, first_contribution_id) is None
    assert db_session.get(OntologyRelationshipContribution, second_contribution_id) is not None
    assert db_session.get(EntityRelationship, relationship_id) is not None

    deleted_contributions, deleted_edges = _staged_cleanup(
        db_session,
        project=project,
        projector_id=second_envelope.projector_id,
        write_scope=second_envelope.write_scope,
        active_keys=[],
    )

    assert deleted_contributions == 1
    assert deleted_edges == 1
    db_session.expire_all()
    assert db_session.get(EntityRelationship, relationship_id) is None


@pytest.mark.integration
def test_active_key_staging_uses_no_per_chunk_temp_tables(
    db_session: Session,
) -> None:
    statements: list[str] = []

    def capture_statement(
        _connection,
        _cursor,
        statement: str,
        _parameters,
        _context,
        _executemany,
    ) -> None:
        statements.append(statement)

    bind = db_session.get_bind()
    event.listen(bind, "before_cursor_execute", capture_statement)
    active_table = create_relationship_contribution_active_key_table(db_session)
    try:
        staged = stage_relationship_contribution_active_keys(
            db_session,
            table_name=active_table,
            contribution_keys=(f"key-{index}" for index in range(10_001)),
        )
        retained = int(
            db_session.execute(text(f"SELECT COUNT(*) FROM {active_table}")).scalar_one()
        )
    finally:
        drop_relationship_contribution_active_key_table(db_session, table_name=active_table)
        event.remove(bind, "before_cursor_execute", capture_statement)

    copy_table_creates = [
        statement
        for statement in statements
        if "CREATE TEMPORARY TABLE" in statement and "_copy" in statement
    ]
    assert staged == 10_001
    assert retained == 10_001
    assert copy_table_creates == []
    assert sum("unnest(CAST" in statement for statement in statements) == 3


@pytest.mark.integration
def test_branch_stale_cleanup_records_a_stageable_relationship_deletion(
    db_session: Session,
    project: Project,
) -> None:
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Relationship cleanup ledger",
        status="active",
    )
    db_session.add(branch)
    db_session.flush()
    with project_branch_scope(branch.id):
        envelope = _projection_envelope(
            db_session,
            project=project,
            projector_id="tabular_relationship_join:branch-cleanup",
        )
        source = create_entity(
            db_session,
            project.id,
            "account",
            "Branch source",
            projection_envelope=envelope,
        )
        target = create_entity(
            db_session,
            project.id,
            "account",
            "Branch target",
            projection_envelope=envelope,
        )
        relationship = create_relationship(
            db_session,
            project.id,
            source.id,
            target.id,
            "knows",
            projection_envelope=envelope,
        )
        upsert_relationship_contribution(
            db_session,
            project_id=project.id,
            relationship=relationship,
            contribution_key="branch-edge",
            relationship_type="knows",
            from_entity_id=source.id,
            to_entity_id=target.id,
            projection_envelope=envelope,
        )
        change = record_branch_change(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            resource_kind="relationship",
            resource_id=relationship.id,
            display_name=relationship.relationship_type,
            details={
                "from_entity_id": source.id,
                "to_entity_id": target.id,
                "relationship_type": relationship.relationship_type,
            },
        )
        assert change is not None
        relationship_id = relationship.id
        change_id = change.id
        change.committed_fingerprint = change.after_fingerprint
        db_session.add(change)
        db_session.flush()
        previous_fingerprint = change.after_fingerprint

        deleted_contributions, deleted_edges = _staged_cleanup(
            db_session,
            project=project,
            projector_id=envelope.projector_id,
            write_scope=envelope.write_scope,
            active_keys=[],
        )

    assert (deleted_contributions, deleted_edges) == (1, 1)
    db_session.expire_all()
    assert db_session.get(EntityRelationship, relationship_id) is None
    deletion = db_session.exec(
        select(ProjectBranchChange).where(ProjectBranchChange.id == change_id)
    ).one()
    assert deletion.change_type == "deleted"
    assert deletion.after_fingerprint != previous_fingerprint
    assert deletion.staged is False


@pytest.mark.integration
def test_staged_cleanup_uses_run_scratch_for_compact_assertions(
    db_session: Session,
    project: Project,
) -> None:
    table = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Compact assertion cleanup",
        pg_table_name="test_compact_assertion_cleanup",
        source_path="test://compact-assertion-cleanup",
        source_filename="rows.csv",
        columns=[{"name": "id", "type": "TEXT"}],
        row_count=1,
    )
    db_session.add(table)
    db_session.flush()
    mapping = TabularOntologyMapping(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        version=1,
        status="active",
        name="Compact assertion cleanup",
        schema_fingerprint="schema",
        mapping_config={"entity_type": "account", "identity_columns": ["id"]},
    )
    db_session.add(mapping)
    db_session.flush()
    projector_id = f"tabular_relationship_join:{mapping.id}"
    envelope = _projection_envelope(
        db_session,
        project=project,
        projector_id=projector_id,
    )
    source = create_entity(
        db_session,
        project.id,
        "account",
        "Compact source",
        projection_envelope=envelope,
    )
    target = create_entity(
        db_session,
        project.id,
        "account",
        "Compact target",
        projection_envelope=envelope,
    )
    active_relationship = create_relationship(
        db_session,
        project.id,
        source.id,
        target.id,
        "active_compact",
        projection_envelope=envelope,
    )
    stale_relationship = create_relationship(
        db_session,
        project.id,
        source.id,
        target.id,
        "stale_compact",
        projection_envelope=envelope,
    )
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
    source_row = EntityTabularContribution(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        mapping_id=mapping.id,
        materialization_run_id=run.id,
        entity_id=source.id,
        row_key="row-1",
        source_columns={},
        identity_values={"id": "source"},
        projection_run_id=envelope.run_id,
    )
    db_session.add(source_row)
    db_session.flush()
    active_assertion_id = uuid.uuid4()
    stale_assertion_id = uuid.uuid4()
    db_session.add_all(
        [
            TabularRelationshipAssertion(
                branch_scope_id=MAIN_NAMESPACE_ID,
                assertion_id=active_assertion_id,
                evidence_id=uuid.uuid4(),
                contribution_key="active-compact",
                entity_tabular_contribution_id=source_row.id,
                relationship_id=active_relationship.id,
                source_columns=["id"],
            ),
            TabularRelationshipAssertion(
                branch_scope_id=MAIN_NAMESPACE_ID,
                assertion_id=stale_assertion_id,
                evidence_id=uuid.uuid4(),
                contribution_key="stale-compact",
                entity_tabular_contribution_id=source_row.id,
                relationship_id=stale_relationship.id,
                source_columns=["id"],
            ),
        ]
    )
    db_session.flush()
    active_relationship_id = active_relationship.id
    stale_relationship_id = stale_relationship.id
    scratch = RunScratch(db_session, run_id=run.id)
    scratch.write_keys(KIND_ASSERTION_ID, {str(active_assertion_id): False})
    deleted_assertions, deleted_edges = (
        delete_stale_relationship_contributions_using_active_key_table(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            projector_id=projector_id,
            write_scope=projector_id,
            active_key_run_id=run.id,
            active_key_generation=scratch.generation,
            active_assertion_run_id=run.id,
        )
    )

    assert (deleted_assertions, deleted_edges) == (1, 1)
    db_session.expire_all()
    assert (
        db_session.get(
            TabularRelationshipAssertion,
            (MAIN_NAMESPACE_ID, active_assertion_id),
        )
        is not None
    )
    assert (
        db_session.get(
            TabularRelationshipAssertion,
            (MAIN_NAMESPACE_ID, stale_assertion_id),
        )
        is None
    )
    assert db_session.get(EntityRelationship, active_relationship_id) is not None
    assert db_session.get(EntityRelationship, stale_relationship_id) is None


def _projection_envelope(
    session: Session,
    *,
    project: Project,
    projector_id: str,
):
    _run, envelope = start_projection_run(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind=AssetKind.DATATABLE,
        source_asset_id=uuid.uuid4(),
        trigger_kind="manual",
        projector_id=projector_id,
        write_scope=projector_id,
        metadata={"projection_stage_order": list(DEFAULT_PROJECTION_STAGE_ORDER)},
        stage_statuses={stage: {"status": "skipped"} for stage in DEFAULT_PROJECTION_STAGE_ORDER},
    )
    return envelope


def _staged_cleanup(
    session: Session,
    *,
    project: Project,
    projector_id: str,
    write_scope: str,
    active_keys: list[str],
) -> tuple[int, int]:
    active_table = create_relationship_contribution_active_key_table(session)
    try:
        stage_relationship_contribution_active_keys(
            session,
            table_name=active_table,
            contribution_keys=active_keys,
        )
        return delete_stale_relationship_contributions_using_active_key_table(
            session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            projector_id=projector_id,
            write_scope=write_scope,
            active_key_table_name=active_table,
        )
    finally:
        drop_relationship_contribution_active_key_table(session, table_name=active_table)
