"""Branch copies retain their source's access requirements and revocation."""

import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from threading import Event

import pytest
from alembic import command
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session, col, select

from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_operations import OntologyOperationTypeDefinition
from backend.models.project_branch_changes import ProjectBranchChange
from backend.models.project_branches import ProjectBranch
from backend.modules.permissions.data_access.store import (
    intern_requirements,
    replace_principal_grants,
)
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.modules.project_branches.copy_on_write import copied_attributes, ensure_working_copy
from backend.modules.project_branches.copy_on_write_bulk import ensure_working_copies
from backend.tests.support.data_access import AccessFixture
from backend.tests.support.data_access import access_fixture as access_fixture
from backend.tests.support.historical_access import at_access_revision, insert_at_revision
from backend.tests.support.historical_access import migration_config as _migration_config
from backend.tests.support.test_database import RUNTIME_ROLE


@dataclass(frozen=True)
class CopyIds:
    source: uuid.UUID
    working: uuid.UUID
    branch: uuid.UUID
    grant: uuid.UUID


def _requirements(f, *keys, marked=False):
    return AccessRequirements(
        frozenset(ScopeRequirement(f.dimension, frozenset({key})) for key in keys),
        frozenset({f.marking}) if marked else frozenset(),
    )


def _grant(owner_engine, f, ids, *keys):
    with Session(owner_engine) as session:
        replace_principal_grants(
            session, f.project, f.principal, source_kind="direct", source_id=ids.grant, key_ids=keys
        )
        session.commit()


def _set_requirements(owner_engine, f, asset_id, requirements):
    with Session(owner_engine) as session:
        requirement = intern_requirements(session, f.project, requirements)
        session.execute(
            text("UPDATE entities SET own_access_tuple_id=:requirement WHERE id=:id"),
            {"requirement": requirement, "id": asset_id},
        )
        session.commit()


def _copy(engine, owner_engine, f, *, bulk=False, classified=True, historical=False):
    with Session(owner_engine) as session:
        source = Entity(
            project_id=f.project,
            tenant_id=f.tenant,
            entity_type="record",
            canonical_name="Access source",
        )
        branch = ProjectBranch(project_id=f.project, tenant_id=f.tenant, name="Access branch")
        if historical:
            # Today's ORM cannot load columns that did not exist at this
            # revision. Seed the copy and ledger as that revision stored them.
            insert_at_revision(session, source)
            insert_at_revision(session, branch)
            working = Entity(
                **{name: getattr(source, name) for name in copied_attributes(Entity)},
                project_branch_id=branch.id,
            )
            insert_at_revision(session, working)
            insert_at_revision(
                session,
                ProjectBranchChange(
                    tenant_id=f.tenant,
                    project_id=f.project,
                    branch_id=branch.id,
                    resource_kind="entity",
                    resource_id=working.id,
                    logical_resource_id=source.id,
                    display_name=source.canonical_name,
                    change_type="updated",
                ),
            )
            session.commit()
            ids = CopyIds(source.id, working.id, branch.id, uuid.uuid4())
            if classified:
                _set_requirements(owner_engine, f, ids.source, _requirements(f, f.first))
                _grant(owner_engine, f, ids, f.first)
            return ids
        session.add_all([source, branch])
        session.commit()
        source_id, branch_id = source.id, branch.id
    grant = uuid.uuid4()
    if classified:
        _set_requirements(owner_engine, f, source_id, _requirements(f, f.first))
        _grant(owner_engine, f, CopyIds(source_id, source_id, branch_id, grant), f.first)
    with (
        tenant_scope(f.tenant),
        principal_scope(f.principal),
        selected_branch_scope(branch_id),
        Session(engine) as session,
    ):
        row = session.get(Entity, source_id)
        assert row is not None
        if bulk:
            working = ensure_working_copies(
                session,
                [row],
                resource_kind="entity",
                display_name=lambda item: item.canonical_name,
            )[0]
        else:
            working = ensure_working_copy(
                session, row, resource_kind="entity", display_name=row.canonical_name
            )
        working_id = working.id
        session.commit()
    return CopyIds(source_id, working_id, branch_id, grant)


def _visible(engine, f, ids):
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        return set(
            session.execute(
                text("SELECT id FROM entities WHERE id IN (:source, :working)"),
                {"source": ids.source, "working": ids.working},
            ).scalars()
        )


@pytest.mark.parametrize("bulk", [False, True])
def test_revocation_hides_source_and_branch_copy(
    engine, owner_engine, access_fixture: AccessFixture, bulk
):
    f = access_fixture
    ids = _copy(engine, owner_engine, f, bulk=bulk)
    assert _visible(engine, f, ids) == {ids.source, ids.working}
    _grant(owner_engine, f, ids)
    assert not _visible(engine, f, ids)


def test_direct_requirement_changes_follow_every_copy(engine, owner_engine, access_fixture):
    f = access_fixture
    ids = _copy(engine, owner_engine, f, classified=False)
    assert _visible(engine, f, ids) == {ids.source, ids.working}
    _set_requirements(owner_engine, f, ids.source, _requirements(f, f.first))
    assert not _visible(engine, f, ids)
    _grant(owner_engine, f, ids, f.first)
    assert _visible(engine, f, ids) == {ids.source, ids.working}
    _set_requirements(
        owner_engine, f, ids.working, _requirements(f, f.first, f.second, marked=True)
    )
    assert not _visible(engine, f, ids)
    _grant(owner_engine, f, ids, f.first, f.second, f.marking)
    assert _visible(engine, f, ids) == {ids.source, ids.working}
    _grant(owner_engine, f, ids, f.second, f.marking)
    assert not _visible(engine, f, ids)


@pytest.mark.parametrize("identity_event", ["delete_source", "delete_copy", "rename_copy"])
def test_deleted_or_reused_identity_keeps_the_logical_policy(
    engine, owner_engine, access_fixture, identity_event
):
    f = access_fixture
    ids = _copy(engine, owner_engine, f)
    deleted_copy = identity_event != "delete_source"
    deleted = ids.working if deleted_copy else ids.source
    surviving = ids.source if deleted_copy else ids.working
    renamed = uuid.uuid4()
    with owner_engine.begin() as connection:
        if identity_event == "rename_copy":
            connection.execute(
                text("DELETE FROM entity_search_terms WHERE entity_id=:id"), {"id": deleted}
            )
            connection.execute(
                text("UPDATE entities SET id=:renamed WHERE id=:id"),
                {"id": deleted, "renamed": renamed},
            )
        else:
            connection.execute(text("DELETE FROM entities WHERE id=:id"), {"id": deleted})
    assert _visible(engine, f, ids) == {surviving}
    _set_requirements(owner_engine, f, surviving, _requirements(f, f.first, marked=True))
    assert not _visible(engine, f, ids)
    if identity_event == "rename_copy":
        renamed_ids = CopyIds(ids.source, renamed, ids.branch, ids.grant)
        assert not _visible(engine, f, renamed_ids)
    with (
        tenant_scope(f.tenant),
        principal_scope(f.principal),
        selected_branch_scope(ids.branch if deleted_copy else None),
        Session(engine) as session,
    ):
        session.add(
            Entity(
                id=deleted,
                project_id=f.project,
                project_branch_id=ids.branch if deleted_copy else None,
                tenant_id=f.tenant,
                entity_type="record",
                canonical_name="Reused source identity",
            )
        )
        with pytest.raises(DBAPIError) as error:
            session.commit()
        assert error.value.orig.pgcode == "42501"
    with (
        selected_branch_scope(ids.branch if deleted_copy else None),
        Session(owner_engine) as session,
    ):
        session.add(
            Entity(
                id=deleted,
                project_id=f.project,
                project_branch_id=ids.branch if deleted_copy else None,
                tenant_id=f.tenant,
                entity_type="record",
                canonical_name="Reused source identity",
            )
        )
        session.commit()
    assert not _visible(engine, f, ids)
    _grant(owner_engine, f, ids, f.first, f.marking)
    assert _visible(engine, f, ids) == {ids.source, ids.working}
    if identity_event == "rename_copy":
        assert _visible(engine, f, renamed_ids) == {ids.source, renamed}


def test_runtime_cannot_change_the_canonical_or_physical_policy(
    engine, owner_engine, access_fixture
):
    f = access_fixture
    ids = _copy(engine, owner_engine, f)
    for statement in (
        "UPDATE lodge_private.logical_asset_access SET own_access_tuple_id=NULL "
        "WHERE project_id=:id",
        "UPDATE entities SET own_access_tuple_id=NULL WHERE id=:id",
    ):
        with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
            with pytest.raises(DBAPIError) as error:
                session.execute(
                    text(statement),
                    {"id": f.project if "lodge_private" in statement else ids.working},
                )
            assert error.value.orig.pgcode == "42501"
    with owner_engine.connect() as connection:
        transaction = connection.begin()
        try:
            connection.execute(text(f"GRANT USAGE ON SCHEMA lodge_private TO {RUNTIME_ROLE}"))
            for table in ("logical_asset_access", "asset_access_instances"):
                assert connection.scalar(text(f"SELECT count(*) FROM lodge_private.{table}")) > 0
                connection.execute(text(f"GRANT SELECT ON lodge_private.{table} TO {RUNTIME_ROLE}"))
            connection.execute(text(f"SET LOCAL ROLE {RUNTIME_ROLE}"))
            for table in ("logical_asset_access", "asset_access_instances"):
                assert connection.scalar(text(f"SELECT count(*) FROM lodge_private.{table}")) == 0
        finally:
            transaction.rollback()
    _grant(owner_engine, f, ids)
    assert not _visible(engine, f, ids)


@at_access_revision("0688")
def test_downgrade_cannot_remove_an_active_copy_policy(engine, owner_engine, access_fixture):
    f = access_fixture
    ids = _copy(engine, owner_engine, f, historical=True)
    with pytest.raises(RuntimeError, match="while access tuples exist"):
        command.downgrade(_migration_config(owner_engine), "0687")
    assert _visible(engine, f, ids) == {ids.source, ids.working}
    _grant(owner_engine, f, ids)
    assert not _visible(engine, f, ids)


@pytest.mark.parametrize("classified", [False, True])
@at_access_revision("0687")
def test_existing_copies_are_reconciled_during_upgrade_or_first_classification(
    engine, owner_engine, access_fixture, classified
):
    f = access_fixture
    config = _migration_config(owner_engine)
    command.downgrade(config, "0687")
    try:
        ids = _copy(engine, owner_engine, f, classified=classified, historical=True)
        _grant(owner_engine, f, ids)
        if classified:
            assert _visible(engine, f, ids) == {ids.working}
        command.upgrade(config, "head")
        if not classified:
            _set_requirements(owner_engine, f, ids.source, _requirements(f, f.first))
        assert not _visible(engine, f, ids)
        _grant(owner_engine, f, ids, f.first)
        assert _visible(engine, f, ids) == {ids.source, ids.working}
    finally:
        command.upgrade(config, "head")


def test_uncopied_records_do_not_allocate_copy_metadata(owner_engine, access_fixture):
    f = access_fixture
    with Session(owner_engine) as session:
        source = Entity(
            project_id=f.project,
            tenant_id=f.tenant,
            entity_type="record",
            canonical_name="Standalone source",
        )
        session.add(source)
        session.commit()
        source_id = source.id
    _set_requirements(owner_engine, f, source_id, _requirements(f, f.first))
    with owner_engine.connect() as connection:
        for table in ("logical_asset_access", "asset_access_instances"):
            assert (
                connection.scalar(
                    text(f"SELECT count(*) FROM lodge_private.{table} WHERE project_id=:id"),
                    {"id": f.project},
                )
                == 0
            )


def test_operation_type_configuration_retains_its_branch_copy_path(
    engine, owner_engine, access_fixture
):
    f = access_fixture
    with Session(owner_engine) as session:
        operation_type = OntologyOperationTypeDefinition(
            project_id=f.project,
            tenant_id=f.tenant,
            name="review",
            display_name="Review",
            target_entity_type="record",
        )
        branch = ProjectBranch(project_id=f.project, tenant_id=f.tenant, name="Operation edits")
        session.add_all([operation_type, branch])
        session.commit()

        source_id, branch_id = operation_type.id, branch.id
    with (
        tenant_scope(f.tenant),
        principal_scope(f.principal),
        selected_branch_scope(branch_id),
        Session(engine) as session,
    ):
        source = session.get(OntologyOperationTypeDefinition, source_id)
        working = ensure_working_copy(
            session, source, resource_kind="ontology_operation", display_name="Review"
        )
        assert working.id != source_id
        assert working.project_branch_id == branch_id
        session.commit()


def test_concurrent_copy_cannot_miss_a_committed_policy_change(
    engine, owner_engine, access_fixture
):
    f = access_fixture
    ids = _copy(engine, owner_engine, f)
    _grant(owner_engine, f, ids, f.first, f.marking)
    with Session(owner_engine) as session:
        branch = ProjectBranch(project_id=f.project, tenant_id=f.tenant, name="Concurrent copy")
        session.add(branch)
        requirement = intern_requirements(
            session, f.project, _requirements(f, f.first, marked=True)
        )
        session.commit()
        branch_id = branch.id
    source_locked, policy_started, copy_proceed = Event(), Event(), Event()
    policy_pid = []

    def copy_record(controlled=False):
        with (
            tenant_scope(f.tenant),
            principal_scope(f.principal),
            selected_branch_scope(branch_id),
            Session(engine) as session,
        ):
            session.execute(text("SET LOCAL lock_timeout='8s'"))
            row = session.exec(
                select(Entity).where(col(Entity.id) == ids.source).with_for_update()
            ).one()
            if controlled:
                source_locked.set()
                assert copy_proceed.wait(10)
            working = ensure_working_copy(
                session, row, resource_kind="entity", display_name=row.canonical_name
            )
            working_id = working.id
            session.commit()
            return working_id

    def classify(controlled=False):
        with Session(owner_engine) as session:
            session.execute(text("SET LOCAL lock_timeout='8s'"))
            if controlled:
                policy_pid.append(session.scalar(text("SELECT pg_backend_pid()")))
                session.execute(
                    text(
                        "SELECT 1 FROM lodge_private.logical_asset_access "
                        "WHERE project_id=:project AND asset_kind='entity' "
                        "AND logical_asset_id=:source FOR NO KEY UPDATE"
                    ),
                    {"project": f.project, "source": ids.source},
                )
                policy_started.set()
            session.execute(
                text("UPDATE entities SET own_access_tuple_id=:requirement WHERE id=:id"),
                {"requirement": requirement, "id": ids.working},
            )
            session.commit()

    with ThreadPoolExecutor(max_workers=2) as executor:
        copy_future = executor.submit(copy_record, True)
        assert source_locked.wait(10)
        policy_future = executor.submit(classify, True)
        try:
            assert policy_started.wait(10)
            deadline = time.monotonic() + 5
            while True:
                with owner_engine.connect() as connection:
                    waiting = connection.scalar(
                        text("SELECT wait_event_type='Lock' FROM pg_stat_activity WHERE pid=:pid"),
                        {"pid": policy_pid[0]},
                    )
                if waiting:
                    break
                assert time.monotonic() < deadline, (
                    "policy projection did not reach the held source"
                )
                time.sleep(0.01)
        finally:
            copy_proceed.set()
        working_id = None
        retry_copy = retry_policy = False
        for name, future in (("copy", copy_future), ("policy", policy_future)):
            try:
                result = future.result(timeout=15)
                if name == "copy":
                    working_id = result
            except DBAPIError as error:
                assert error.orig.pgcode == "40P01"
                if name == "copy":
                    retry_copy = True
                else:
                    retry_policy = True
        assert not (retry_copy and retry_policy)
    if retry_policy:
        classify()
    if retry_copy:
        working_id = copy_record()
    assert working_id is not None
    _grant(owner_engine, f, ids, f.first)
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        assert (
            not session.execute(
                text("SELECT id FROM entities WHERE project_id=:project"), {"project": f.project}
            )
            .scalars()
            .all()
        )
