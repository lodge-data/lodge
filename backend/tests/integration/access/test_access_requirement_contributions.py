"""Each source owns its contributions and the target carries their combination."""

import uuid

import pytest
from alembic import command
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.knowledge.entities import Entity
from backend.models.project_branch_changes import ProjectBranchChange
from backend.models.project_branches import ProjectBranch
from backend.modules.assets.types import AssetKind
from backend.modules.permissions.data_access.contributions import (
    Contribution,
    recompute_target,
    replace_source_contributions,
)
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.modules.project_branches.copy_on_write import copied_attributes, ensure_working_copy
from backend.tests.support.data_access import access_fixture as access_fixture
from backend.tests.support.historical_access import (
    at_access_revision,
    insert_at_revision,
    migration_config,
)


def _requirements(f, *keys, marked=False):
    return AccessRequirements(
        frozenset(ScopeRequirement(f.dimension, frozenset({key})) for key in keys),
        frozenset({f.marking}) if marked else frozenset(),
    )


def _entity(session, f, name="Subject"):
    entity = Entity(
        project_id=f.project, tenant_id=f.tenant, entity_type="record", canonical_name=name
    )
    insert_at_revision(session, entity)
    session.commit()
    return entity


def _historical_copy(owner_engine, f):
    """Seed a Main record and its branch working copy as the historical schema stored them.

    Today's copy-on-write code writes today's columns, so the copy and its
    change ledger row are inserted directly; the ledger trigger installed by
    0688 links the copy to its logical record exactly as a real fork would.
    """
    with Session(owner_engine) as session:
        source = _entity(session, f, "Access source")
        branch = ProjectBranch(project_id=f.project, tenant_id=f.tenant, name="Access branch")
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
    return source.id, working.id


def _put(session, f, source_kind, source_id, entity_id, requirements):
    count = replace_source_contributions(
        session,
        f.project,
        source_kind=source_kind,
        source_id=source_id,
        contributions=[Contribution(AssetKind.ENTITY, entity_id, requirements)],
    )
    session.commit()
    return count


def _effective(session, table, entity_id):
    return session.execute(
        text(
            f"SELECT t.scope_requirements, t.markings FROM {table} e "
            "LEFT JOIN access_tuples t ON t.id = e.own_access_tuple_id WHERE e.id = :id"
        ),
        {"id": entity_id},
    ).one()


def test_sources_combine_and_withdraw_independently(owner_engine, access_fixture):
    f = access_fixture
    folder, rule = uuid.uuid4(), uuid.uuid4()
    with Session(owner_engine) as session:
        entity_id = _entity(session, f).id
        _put(session, f, "rule", rule, entity_id, _requirements(f, f.first))
        scopes, markings = _effective(session, "entities", entity_id)
        assert len(scopes) == 1 and not markings
        _put(session, f, "folder", folder, entity_id, _requirements(f, f.second, marked=True))
        scopes, markings = _effective(session, "entities", entity_id)
        # Same-dimension requirements from different sources stay separate clauses.
        assert len(scopes) == 2 and markings == [f.marking]
        # Replacing a source's set swaps only that source's part.
        _put(session, f, "rule", rule, entity_id, _requirements(f, f.second))
        scopes, markings = _effective(session, "entities", entity_id)
        assert [s["acceptable_keys"] for s in scopes] == [[str(f.second)]] and markings == [
            f.marking
        ]
        # Withdrawing one source leaves the other; withdrawing both reopens the record.
        assert _put(session, f, "rule", rule, entity_id, AccessRequirements()) == 1
        scopes, markings = _effective(session, "entities", entity_id)
        assert len(scopes) == 1 and markings == [f.marking]
        _put(session, f, "folder", folder, entity_id, AccessRequirements())
        assert _effective(session, "entities", entity_id) == (None, None)


def test_replace_recomputes_targets_dropped_from_the_set(owner_engine, access_fixture):
    f = access_fixture
    rule = uuid.uuid4()
    with Session(owner_engine) as session:
        first, second = _entity(session, f).id, _entity(session, f).id
        requirement = _requirements(f, f.first)
        replace_source_contributions(
            session,
            f.project,
            source_kind="rule",
            source_id=rule,
            contributions=[
                Contribution(AssetKind.ENTITY, first, requirement),
                Contribution(AssetKind.ENTITY, second, requirement),
            ],
        )
        session.commit()
        _put(session, f, "rule", rule, first, requirement)
        assert _effective(session, "entities", second) == (None, None)
        assert _effective(session, "entities", first)[0] is not None
        assert recompute_target(session, f.project, AssetKind.ENTITY, first) is not None


def test_branch_copies_follow_the_logical_asset(engine, owner_engine, access_fixture):
    f = access_fixture
    rule = uuid.uuid4()
    with Session(owner_engine) as session:
        source = _entity(session, f).id
        branch = ProjectBranch(project_id=f.project, tenant_id=f.tenant, name="Contribution branch")
        session.add(branch)
        session.commit()
        branch_id = branch.id
    with (
        tenant_scope(f.tenant),
        principal_scope(f.principal),
        selected_branch_scope(branch_id),
        Session(engine) as session,
    ):
        row = session.get(Entity, source)
        assert row is not None
        copy = ensure_working_copy(
            session, row, resource_kind="entity", display_name=row.canonical_name
        ).id
        session.commit()
    with Session(owner_engine) as session:
        # A contribution addressed to the branch copy lands on the logical asset.
        _put(session, f, "rule", rule, copy, _requirements(f, f.first))
        assert _effective(session, "entities", source)[0] is not None
        assert _effective(session, "entities", copy)[0] is not None
        _put(session, f, "rule", rule, source, AccessRequirements())
        assert _effective(session, "entities", source) == (None, None)
        assert _effective(session, "entities", copy) == (None, None)


@pytest.mark.parametrize("family", ["standalone", "copies", "deleted_family"])
@at_access_revision("0689")
def test_upgrade_keeps_existing_classification_when_new_sources_are_added(
    engine, owner_engine, access_fixture, family
):
    from backend.modules.permissions.data_access.store import (
        intern_requirements,
        replace_principal_grants,
    )

    f = access_fixture
    if family == "standalone":
        with Session(owner_engine) as session:
            source, working = _entity(session, f).id, None
    else:
        source, working = _historical_copy(owner_engine, f)
    with Session(owner_engine) as session:
        requirement = intern_requirements(session, f.project, _requirements(f, f.first))
        session.execute(
            text("UPDATE entities SET own_access_tuple_id=:tuple WHERE id=:id"),
            {"tuple": requirement, "id": source},
        )
        if family == "deleted_family":
            session.execute(
                text("DELETE FROM entities WHERE id IN (:source, :copy)"),
                {"source": source, "copy": working},
            )
        session.commit()
    command.upgrade(migration_config(owner_engine), "head")
    with Session(owner_engine) as session:
        folder = uuid.uuid4()
        _put(session, f, "folder", folder, source, _requirements(f, f.second))
        # Withdrawing a newer source must preserve the imported direct floor.
        _put(session, f, "folder", folder, source, AccessRequirements())
        _put(session, f, "folder", folder, source, _requirements(f, f.second))
        if family == "deleted_family":
            session.add(
                Entity(
                    id=source,
                    project_id=f.project,
                    tenant_id=f.tenant,
                    entity_type="record",
                    canonical_name="Restored subject",
                )
            )
            session.commit()
        replace_principal_grants(
            session,
            f.project,
            f.principal,
            source_kind="direct",
            source_id=uuid.uuid4(),
            key_ids=[f.second],
        )
        session.commit()
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        assert session.scalar(text("SELECT id FROM entities WHERE id=:id"), {"id": source}) is None


@pytest.mark.parametrize("reprovision", [False, True])
def test_runtime_cannot_read_or_change_contributions(
    engine, owner_engine, access_fixture, reprovision
):
    from backend.core.db.app_role import provision_app_role

    f = access_fixture
    with Session(owner_engine) as session:
        source = _entity(session, f).id
        _put(session, f, "direct", uuid.uuid4(), source, _requirements(f, f.first))
        requirement = session.scalar(
            text("SELECT own_access_tuple_id FROM entities WHERE id=:id"), {"id": source}
        )
    if reprovision:
        provision_app_role(owner_engine)
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        assert session.scalar(text("SELECT count(*) FROM access_requirement_contributions")) == 0
    statements = (
        "SELECT lodge_recompute_access_requirement(:p, 'entity', :id)",
        "SELECT lodge_replace_access_contributions(:p, 'direct', :id, "
        "jsonb_build_array(jsonb_build_object('target_kind', 'entity', "
        "'target_id', CAST(:id AS uuid), 'tuple_id', CAST(:requirement AS uuid))))",
        "SELECT lodge_private.logical_access_target(:p, 'entity', :id)",
        "INSERT INTO access_requirement_contributions "
        "(tenant_id,project_id,target_kind,target_id,source_kind,source_id,tuple_id) "
        "VALUES (:tenant, :p, 'entity', :id, 'direct', :id, :requirement)",
    )
    for statement in statements:
        with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
            with pytest.raises(DBAPIError) as error:
                session.execute(
                    text(statement),
                    {"p": f.project, "id": source, "tenant": f.tenant, "requirement": requirement},
                )
            assert error.value.orig.pgcode == "42501"
    for verb in (
        "UPDATE access_requirement_contributions SET tuple_id=tuple_id",
        "DELETE FROM access_requirement_contributions",
    ):
        with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
            assert session.execute(text(verb)).rowcount == 0


def test_restored_history_keeps_its_requirement_after_folder_changes(
    engine, owner_engine, access_fixture
):
    from backend.modules.permissions.data_access.store import replace_principal_grants
    from backend.tests.integration.access.test_history_data_access_inheritance import _capture, _classify

    f = access_fixture
    source, version, grant = _capture(owner_engine, f, classified=True)
    _classify(owner_engine, f, source, restricted=False)
    with Session(owner_engine) as session:
        replace_principal_grants(
            session,
            f.project,
            f.principal,
            source_kind="direct",
            source_id=grant,
            key_ids=[f.first],
        )
        session.commit()
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        session.execute(
            text("SELECT lodge_inherit_history_access('entity', :source, :version)"),
            {"source": source, "version": version},
        )
        session.commit()
    with Session(owner_engine) as session:
        folder = uuid.uuid4()
        _put(session, f, "folder", folder, source, _requirements(f, f.second))
        _put(session, f, "folder", folder, source, AccessRequirements())
        replace_principal_grants(
            session,
            f.project,
            f.principal,
            source_kind="direct",
            source_id=grant,
            key_ids=[f.second],
        )
        session.commit()
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        assert session.scalar(text("SELECT id FROM entities WHERE id=:id"), {"id": source}) is None
