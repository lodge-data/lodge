"""Runtime callers cannot forge history labels or lose them while merging."""

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.documents.documents import Document
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_operations import OntologyOperationTypeDefinition
from backend.models.project_branches import ProjectBranch
from backend.modules.project_branches.merge_children import (
    _promote_asset_versions,
    promote_committed_asset_children,
)
from backend.modules.versions.core.service import create_version
from backend.tests.integration.access.test_history_data_access_inheritance import (
    _capture,
    _classify,
    _read,
)
from backend.tests.integration.branches.test_branch_data_access_inheritance import _copy
from backend.tests.support.data_access import access_fixture as access_fixture
from backend.tests.support.tenants import add_tenant


def test_operation_configuration_merge_does_not_treat_its_id_as_a_run(
    engine, owner_engine, access_fixture
):
    f = access_fixture
    with Session(owner_engine) as session:
        operation = OntologyOperationTypeDefinition(
            project_id=f.project,
            tenant_id=f.tenant,
            name="review_" + uuid.uuid4().hex,
            display_name="Review",
            target_entity_type="record",
        )
        branch = ProjectBranch(project_id=f.project, tenant_id=f.tenant, name="Configuration")
        session.add_all([operation, branch])
        session.commit()
        operation_id, branch_id = operation.id, branch.id
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        operation = session.get(OntologyOperationTypeDefinition, operation_id)
        promote_committed_asset_children(
            session,
            branch_id=branch_id,
            resource_kind="ontology_operation",
            row=operation,
        )
        session.commit()
        assert session.get(OntologyOperationTypeDefinition, operation_id) is not None


@pytest.mark.parametrize(
    "assignment",
    [
        "access_parent_resolved=FALSE",
        "access_origin_known=FALSE",
        "own_access_tuple_id=:forged",
        "access_tuple_id=:forged",
        "project_id=:forged",
        "tenant_id=:forged",
    ],
)
def test_runtime_cannot_forge_history_projection(engine, owner_engine, access_fixture, assignment):
    f = access_fixture
    _, version, _ = _capture(owner_engine, f, classified=False)
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        with pytest.raises(DBAPIError) as error:
            session.execute(
                text(f"UPDATE asset_versions SET {assignment} WHERE id=:id"),
                {"id": version, "forged": uuid.uuid4()},
            )
        assert error.value.orig.pgcode == "42501"


def test_snapshot_payload_is_immutable(engine, owner_engine, access_fixture):
    f = access_fixture
    _, version, _ = _capture(owner_engine, f, classified=False)
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        with pytest.raises(DBAPIError) as error:
            session.execute(
                text("UPDATE asset_versions SET snapshot='{}'::jsonb WHERE id=:id"), {"id": version}
            )
        assert error.value.orig.pgcode == "55000"


@pytest.mark.parametrize("move_project", [False, True])
def test_history_follows_only_an_authorized_project_tenant_move(
    engine, owner_engine, access_fixture, move_project
):
    f = access_fixture
    source, version, _ = _capture(owner_engine, f, classified=False)
    with Session(owner_engine) as session:
        destination = add_tenant(session)
        session.commit()
    with owner_engine.begin() as connection:
        if move_project:
            connection.execute(
                text("UPDATE projects SET tenant_id=:tenant WHERE id=:id"),
                {"tenant": destination, "id": f.project},
            )
            # The owner must belong to the destination tenant to retain
            # project access after its tenant changes.
            connection.execute(
                text("UPDATE users SET tenant_id=:tenant WHERE id=:id"),
                {"tenant": destination, "id": f.principal.principal_id},
            )
        connection.execute(
            text("UPDATE entities SET tenant_id=:tenant WHERE id=:id"),
            {"tenant": destination, "id": source},
        )
    with tenant_scope(destination), principal_scope(f.principal), Session(engine) as session:
        payload = session.scalar(
            text("SELECT snapshot FROM asset_versions WHERE id=:id"), {"id": version}
        )
    assert payload == ({"text": "Historical payload"} if move_project else None)
    assert _read(engine, f, source, version) == (False, None)


@pytest.mark.parametrize("helper", ["restore", "merge"])
@pytest.mark.parametrize(
    "caller", ["no_principal", "wrong_tenant", "missing_grant", "unrelated_asset"]
)
def test_history_write_helpers_deny_unavailable_sources(
    engine, owner_engine, access_fixture, helper, caller
):
    f = access_fixture
    ids = _copy(engine, owner_engine, f, classified=False)
    with Session(owner_engine) as session:
        version = create_version(session, "entity", ids.source, {"text": "Saved value"})
        session.commit()
        version_id = version.id
    if caller == "missing_grant":
        _classify(owner_engine, f, ids.source, restricted=True)
    principal = None if caller == "no_principal" else f.principal
    tenant = uuid.uuid4() if caller == "wrong_tenant" else f.tenant
    target = ids.source
    if caller == "unrelated_asset":
        with Session(owner_engine) as owner:
            unrelated = Entity(
                project_id=f.project,
                tenant_id=f.tenant,
                entity_type="record",
                canonical_name="Unrelated source",
            )
            owner.add(unrelated)
            owner.commit()
            target = unrelated.id
    statement = (
        "SELECT lodge_inherit_history_access('entity', :target, :version)"
        if helper == "restore"
        else "SELECT lodge_promote_asset_history('entity', :source, :target, :branch)"
    )
    with tenant_scope(tenant), principal_scope(principal), Session(engine) as session:
        with pytest.raises(DBAPIError) as error:
            session.execute(
                text(statement),
                {
                    "source": ids.working,
                    "target": target,
                    "version": version_id,
                    "branch": ids.branch,
                },
            )
        assert error.value.orig.pgcode == "42501"


@pytest.mark.parametrize("moved_to_project", [False, True])
def test_personal_document_history_recovers_only_under_its_original_owner(
    engine, owner_engine, access_fixture, moved_to_project
):
    f = access_fixture
    with Session(owner_engine) as session:
        source = Document(title="Personal source", source_path="source.txt", tenant_id=f.tenant)
        session.add(source)
        session.flush()
        version = create_version(session, "document", source.id, {"text": "Complete value"})
        session.commit()
        source_id, version_id = source.id, version.id
    with owner_engine.begin() as connection:
        connection.execute(text("DELETE FROM documents WHERE id=:id"), {"id": source_id})
    assert _read(engine, f, source_id, version_id)[1] is None
    with Session(owner_engine) as session:
        session.add(
            Document(
                id=source_id,
                title="Restored source",
                source_path="source.txt",
                tenant_id=f.tenant,
                project_id=f.project if moved_to_project else None,
            )
        )
        session.commit()
    expected = None if moved_to_project else {"text": "Complete value"}
    assert _read(engine, f, source_id, version_id)[1] == expected


def test_merge_version_number_includes_hidden_main_history(engine, owner_engine, access_fixture):
    f = access_fixture
    ids = _copy(engine, owner_engine, f, classified=False)
    _classify(owner_engine, f, ids.source, restricted=True)
    with Session(owner_engine) as session:
        hidden = create_version(session, "entity", ids.source, {"text": "Private main"})
        session.commit()
        hidden_id = hidden.id
    with selected_branch_scope(ids.branch), Session(owner_engine) as session:
        hidden_branch = create_version(session, "entity", ids.working, {"text": "Private branch"})
        session.commit()
        hidden_branch_id = hidden_branch.id
    _classify(owner_engine, f, ids.source, restricted=False)
    with selected_branch_scope(ids.branch), Session(owner_engine) as session:
        branch = create_version(session, "entity", ids.working, {"text": "Public branch"})
        session.commit()
        branch_id = branch.id
    assert _read(engine, f, ids.source, hidden_id)[1] is None
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        _promote_asset_versions(
            session,
            branch_id=ids.branch,
            resource_kind="entity",
            branch_resource_id=ids.working,
            main_resource_id=ids.source,
        )
        session.commit()
        assert (
            session.scalar(
                text("SELECT version_number FROM asset_versions WHERE id=:id"), {"id": branch_id}
            )
            == 3
        )
        assert (
            session.scalar(
                text("SELECT snapshot FROM asset_versions WHERE id=:id"), {"id": hidden_branch_id}
            )
            is None
        )
    with owner_engine.connect() as connection:
        assert connection.execute(
            text(
                "SELECT asset_id,version_number,project_branch_id FROM asset_versions WHERE id=:id"
            ),
            {"id": hidden_branch_id},
        ).one() == (ids.source, 2, None)
    assert _read(engine, f, ids.source, hidden_id)[1] is None


def test_deleted_source_hides_history_and_reuse_keeps_captured_requirement(
    engine, owner_engine, access_fixture
):
    f = access_fixture
    source, version, _ = _capture(owner_engine, f, classified=True)
    with owner_engine.begin() as connection:
        connection.execute(text("DELETE FROM entities WHERE id=:id"), {"id": source})
        assert connection.scalar(
            text("SELECT snapshot FROM asset_versions WHERE id=:id"), {"id": version}
        ) == {"text": "Historical payload"}
    assert _read(engine, f, source, version) == (False, None)
    with Session(owner_engine) as session:
        session.add(
            Entity(
                id=source,
                project_id=f.project,
                tenant_id=f.tenant,
                entity_type="record",
                canonical_name="New public value",
            )
        )
        session.commit()
    assert _read(engine, f, source, version) == (True, None)
