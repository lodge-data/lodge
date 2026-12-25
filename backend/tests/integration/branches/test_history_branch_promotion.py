"""Branch history keeps its audience while identities and ownership move."""

import hashlib
import json
import uuid
from datetime import datetime, timezone

import pytest
from alembic import command
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_operation_input_snapshots import (
    OntologyOperationInputSnapshot,
)
from backend.models.knowledge.ontology_operations import (
    OntologyOperationRun,
    OntologyOperationTypeDefinition,
)
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.schema_snapshots import DataTableSchemaSnapshot
from backend.modules.project_branches.merge_children import promote_committed_asset_children
from backend.modules.project_branches.merge_operation_runs import (
    promote_operation_input_snapshots,
    promote_operation_runs,
)
from backend.tests.integration.branches.test_branch_data_access_inheritance import _copy, _migration_config
from backend.tests.integration.access.test_history_data_access_inheritance import _classify, _grant
from backend.tests.support.data_access import access_fixture as access_fixture
from backend.tests.support.historical_access import at_access_revision, insert_at_revision


def _operation_snapshot(owner_engine, f, target, reference, branch=None):
    encoded = json.dumps(
        {"entities": [{"id": str(reference), "detail": "Full input ☃"}], "relationships": []},
        indent=2,
    )
    with selected_branch_scope(branch), Session(owner_engine) as session:
        operation = OntologyOperationTypeDefinition(
            project_id=f.project,
            tenant_id=f.tenant,
            name="history_" + uuid.uuid4().hex,
            display_name="History",
            target_entity_type="record",
        )
        session.add(operation)
        session.flush()
        run = OntologyOperationRun(
            project_id=f.project,
            tenant_id=f.tenant,
            operation_type_id=operation.id,
            target_entity_id=target,
            project_branch_id=branch,
            status="succeeded",
        )
        insert_at_revision(session, run)
        snapshot = OntologyOperationInputSnapshot(
            project_id=f.project,
            tenant_id=f.tenant,
            operation_run_id=run.id,
            project_branch_id=branch,
            snapshot=encoded,
            sha256=hashlib.sha256(encoded.encode()).hexdigest(),
        )
        session.add(snapshot)
        session.commit()
        return run.id, operation.id, snapshot.id, encoded


def _cleanup_operation(owner_engine, run, operation):
    with owner_engine.begin() as connection:
        connection.execute(text("DELETE FROM ontology_operation_runs WHERE id=:id"), {"id": run})
        connection.execute(
            text("DELETE FROM ontology_operation_type_definitions WHERE id=:id"), {"id": operation}
        )


def _read(engine, f, table, column, snapshot):
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        return session.scalar(text(f"SELECT {column} FROM {table} WHERE id=:id"), {"id": snapshot})


@pytest.mark.parametrize("legacy_copy", [False, True])
@at_access_revision("0687", when="legacy_copy")
def test_graph_input_follows_a_retired_branch_identity(
    engine, owner_engine, access_fixture, legacy_copy
):
    f = access_fixture
    config = _migration_config(owner_engine)
    if legacy_copy:
        command.downgrade(config, "0687")
    try:
        ids = _copy(engine, owner_engine, f, classified=False, historical=legacy_copy)
    finally:
        if legacy_copy:
            command.upgrade(config, "head")
    run, operation, snapshot, encoded = _operation_snapshot(
        owner_engine, f, ids.source, ids.working
    )
    try:
        with owner_engine.begin() as connection:
            connection.execute(text("DELETE FROM entities WHERE id=:id"), {"id": ids.working})
        _classify(owner_engine, f, ids.source, restricted=True)
        assert _read(engine, f, "ontology_operation_input_snapshots", "snapshot", snapshot) is None
        _grant(owner_engine, f, uuid.uuid4(), allowed=True)
        assert (
            _read(engine, f, "ontology_operation_input_snapshots", "snapshot", snapshot) == encoded
        )
    finally:
        _cleanup_operation(owner_engine, run, operation)


def test_hidden_schema_snapshot_is_promoted_without_reading_its_payload(
    engine, owner_engine, access_fixture
):
    f = access_fixture
    with Session(owner_engine) as session:
        source = DataTable(
            project_id=f.project,
            tenant_id=f.tenant,
            display_name="Schema source",
            pg_table_name="history_" + uuid.uuid4().hex,
        )
        branch = ProjectBranch(project_id=f.project, tenant_id=f.tenant, name="Schema history")
        session.add_all([source, branch])
        session.commit()
        source_id, branch_id = source.id, branch.id
    _classify(owner_engine, f, source_id, restricted=True, table="data_tables")
    payload = [{"name": "detail", "type": "text", "description": "Full private schema"}]
    with selected_branch_scope(branch_id), Session(owner_engine) as session:
        snapshot = DataTableSchemaSnapshot(
            datatable_id=source_id,
            tenant_id=f.tenant,
            project_branch_id=branch_id,
            schema_snapshot=payload,
            captured_at=datetime.now(timezone.utc),
        )
        session.add(snapshot)
        session.commit()
        snapshot_id = snapshot.id
    _classify(owner_engine, f, source_id, restricted=False, table="data_tables")
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        source = session.get(DataTable, source_id)
        promote_committed_asset_children(
            session, branch_id=branch_id, resource_kind="datatable", row=source
        )
        session.commit()
    with owner_engine.connect() as connection:
        assert (
            connection.scalar(
                text("SELECT project_branch_id FROM datatable_schema_snapshots WHERE id=:id"),
                {"id": snapshot_id},
            )
            is None
        )
    assert _read(engine, f, "datatable_schema_snapshots", "schema_snapshot", snapshot_id) is None
    _grant(owner_engine, f, uuid.uuid4(), allowed=True)
    assert _read(engine, f, "datatable_schema_snapshots", "schema_snapshot", snapshot_id) == payload


def test_hidden_operation_input_is_promoted_with_its_run(engine, owner_engine, access_fixture):
    f = access_fixture
    with Session(owner_engine) as session:
        source = Entity(
            project_id=f.project,
            tenant_id=f.tenant,
            entity_type="record",
            canonical_name="Input source",
        )
        branch = ProjectBranch(project_id=f.project, tenant_id=f.tenant, name="Input history")
        session.add_all([source, branch])
        session.commit()
        source_id, branch_id = source.id, branch.id
    _classify(owner_engine, f, source_id, restricted=True)
    run, operation, snapshot, encoded = _operation_snapshot(
        owner_engine, f, source_id, source_id, branch_id
    )
    try:
        _classify(owner_engine, f, source_id, restricted=False)
        with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
            promoted = promote_operation_runs(
                session,
                branch_id=branch_id,
                entity_ids={source_id: source_id},
                operation_type_ids={},
                committed_run_ids={run},
            )
            assert promoted == {run}
            assert (
                promote_operation_input_snapshots(
                    session, branch_id=branch_id, operation_run_ids=promoted
                )
                == 1
            )
            session.commit()
        with owner_engine.connect() as connection:
            assert (
                connection.scalar(
                    text(
                        "SELECT project_branch_id FROM ontology_operation_input_snapshots "
                        "WHERE id=:id"
                    ),
                    {"id": snapshot},
                )
                is None
            )
        assert _read(engine, f, "ontology_operation_input_snapshots", "snapshot", snapshot) is None
        _grant(owner_engine, f, uuid.uuid4(), allowed=True)
        assert (
            _read(engine, f, "ontology_operation_input_snapshots", "snapshot", snapshot) == encoded
        )
    finally:
        _cleanup_operation(owner_engine, run, operation)


def test_graph_input_keeps_original_identity_while_following_a_renamed_source(
    engine, owner_engine, access_fixture
):
    f = access_fixture
    with Session(owner_engine) as session:
        target = Entity(
            project_id=f.project, tenant_id=f.tenant, entity_type="record", canonical_name="Target"
        )
        source = Entity(
            project_id=f.project, tenant_id=f.tenant, entity_type="record", canonical_name="Input"
        )
        session.add_all([target, source])
        session.commit()
        target_id, original_id = target.id, source.id
    run, operation, snapshot, encoded = _operation_snapshot(owner_engine, f, target_id, original_id)
    current_id = uuid.uuid4()
    try:
        with owner_engine.begin() as connection:
            connection.execute(
                text("DELETE FROM entity_search_terms WHERE entity_id=:id"), {"id": original_id}
            )
            connection.execute(
                text("UPDATE entities SET id=:current WHERE id=:old"),
                {"current": current_id, "old": original_id},
            )
        _classify(owner_engine, f, current_id, restricted=True)
        assert _read(engine, f, "ontology_operation_input_snapshots", "snapshot", snapshot) is None
        with owner_engine.connect() as connection:
            assert connection.execute(
                text(
                    "SELECT source_id,access_source_id FROM lodge_private.history_graph_inputs "
                    "WHERE snapshot_id=:id"
                ),
                {"id": snapshot},
            ).one() == (original_id, current_id)
        _grant(owner_engine, f, uuid.uuid4(), allowed=True)
        assert (
            _read(engine, f, "ontology_operation_input_snapshots", "snapshot", snapshot) == encoded
        )
    finally:
        _cleanup_operation(owner_engine, run, operation)


@pytest.mark.parametrize(
    "caller",
    ["no_principal", "wrong_tenant", "private_parent", "foreign_branch", "unpromoted_parent"],
)
def test_operation_input_promotion_requires_an_authorized_main_parent(
    engine, owner_engine, access_fixture, caller
):
    f = access_fixture
    other_project = None
    with Session(owner_engine) as session:
        source = Entity(
            project_id=f.project, tenant_id=f.tenant, entity_type="record", canonical_name="Input"
        )
        branch = ProjectBranch(project_id=f.project, tenant_id=f.tenant, name="Input promotion")
        session.add_all([source, branch])
        session.commit()
        source_id, branch_id = source.id, branch.id
    run, operation, snapshot, _ = _operation_snapshot(
        owner_engine, f, source_id, source_id, branch_id
    )
    try:
        if caller != "unpromoted_parent":
            with Session(owner_engine) as session:
                promote_operation_runs(
                    session,
                    branch_id=branch_id,
                    entity_ids={source_id: source_id},
                    operation_type_ids={},
                    committed_run_ids={run},
                )
                session.commit()
        if caller == "private_parent":
            _classify(owner_engine, f, run, restricted=True, table="ontology_operation_runs")
        if caller == "foreign_branch":
            with Session(owner_engine) as session:
                project = Project(
                    name="Other project",
                    tenant_id=f.tenant,
                    owner_id=uuid.UUID(f.principal.principal_id),
                )
                session.add(project)
                session.flush()
                other_project = project.id
                other = ProjectBranch(
                    project_id=project.id, tenant_id=f.tenant, name="Other branch"
                )
                session.add(other)
                session.commit()
                branch_id = other.id
        with (
            tenant_scope(uuid.uuid4() if caller == "wrong_tenant" else f.tenant),
            principal_scope(None if caller == "no_principal" else f.principal),
            Session(engine) as session,
        ):
            with pytest.raises(DBAPIError) as error:
                session.execute(
                    text(
                        "SELECT lodge_promote_operation_input_history"
                        "(:branch, CAST(:runs AS uuid[]))"
                    ),
                    {"branch": branch_id, "runs": [run]},
                )
            assert error.value.orig.pgcode == "42501"
    finally:
        _cleanup_operation(owner_engine, run, operation)
        if other_project:
            with owner_engine.begin() as connection:
                connection.execute(text("DELETE FROM projects WHERE id=:id"), {"id": other_project})
