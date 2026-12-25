"""Cross-project link authorization and lifecycle protections."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError

from backend.tests.integration.access.test_cross_project_link_access import (
    ALL_EDGES,
    ALL_PROJECTION_EDGES,
    ALL_PROJECTION_NODES,
    Links,
    _as,
    _insert_edge,
    _insert_entity,
    _seen,
)
from backend.tests.support.project_read_world import ProjectReadWorld, rows_seen

pytest_plugins = ("backend.tests.integration.access.test_cross_project_link_access",)
pytestmark = pytest.mark.integration


def test_a_reader_without_the_foreign_endpoint_key_cannot_see_the_link(
    engine: Engine, owner_engine: Engine, world: ProjectReadWorld, links: Links
) -> None:
    from sqlmodel import Session

    from backend.modules.permissions.data_access.store import intern_requirements
    from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
    from backend.tests.integration.access.test_project_read_access import _define_scope

    dimension, keys = _define_scope(owner_engine, world, "restricted")
    with Session(owner_engine) as session:
        tuple_id = intern_requirements(
            session,
            world.project_a,
            AccessRequirements(
                frozenset({ScopeRequirement(dimension, frozenset({keys["restricted"]}))})
            ),
        )
        session.execute(
            text(
                "UPDATE entities SET own_access_tuple_id = :tuple WHERE id = "
                "(SELECT to_entity_id FROM entity_relationships WHERE id = :edge)"
            ),
            {"tuple": tuple_id, "edge": links.b_to_a},
        )
        session.commit()

    reader = world.tenant_role_holder
    assert links.b_to_a not in _seen(engine, world, reader, ALL_EDGES)
    assert links.projection_edge not in _seen(engine, world, reader, ALL_PROJECTION_EDGES)
    assert links.foreign_node not in _seen(engine, world, reader, ALL_PROJECTION_NODES)


def test_hidden_foreign_links_still_bypass_the_shared_read_cache(
    engine: Engine, world: ProjectReadWorld, links: Links
) -> None:
    from sqlmodel import Session

    from backend.core.middleware.principal_context import principal_scope
    from backend.core.middleware.tenant_context import tenant_scope
    from backend.modules.ontology.read_cache.fence import CROSS_PROJECT_REASON, read_fence

    # The linking project has no type declaration in this fixture, and this
    # reader cannot see the target project or its edge.
    with (
        Session(engine) as session,
        tenant_scope(world.tenant),
        principal_scope(_as(world.group_member)),
    ):
        fence = read_fence(
            session, project_id=world.project_b, entity_type=None, relationships=True
        )
        assert CROSS_PROJECT_REASON in fence.dependent_reasons
    # The probe answers within the caller's organization only, like
    # lodge_project_has_access_tuples: a caller of another tenant learns nothing.
    with (
        Session(engine) as session,
        tenant_scope(world.other_tenant),
        principal_scope(_as(world.stranger)),
    ):
        assert not session.execute(
            text("SELECT public.lodge_project_has_cross_project_links(:project)"),
            {"project": world.project_b},
        ).scalar_one()


def test_a_nonmember_cannot_probe_another_projects_inbound_links(
    engine: Engine, owner_engine: Engine, world: ProjectReadWorld, links: Links
) -> None:
    seen = rows_seen(
        engine,
        _as(world.stranger),
        world.tenant,
        "SELECT linking_project_id FROM public.lodge_inbound_link_projects(:owner)",
        owner=world.project_a,
    )
    assert world.project_b not in seen
    with owner_engine.connect() as connection:
        entity_id = connection.execute(
            text("SELECT to_entity_id FROM entity_relationships WHERE id = :id"),
            {"id": links.b_to_a},
        ).scalar_one()
    seen_for_entity = rows_seen(
        engine,
        _as(world.stranger),
        world.tenant,
        "SELECT linking_project_id FROM "
        "public.lodge_inbound_link_entities(ARRAY[CAST(:id AS uuid)])",
        id=entity_id,
    )
    assert world.project_b not in seen_for_entity


def test_a_reader_of_the_owner_cannot_identify_an_unreadable_linking_project(
    engine: Engine, owner_engine: Engine, world: ProjectReadWorld, links: Links
) -> None:
    seen = rows_seen(
        engine,
        _as(world.member),
        world.tenant,
        "SELECT linking_project_id FROM public.lodge_inbound_link_projects(:owner)",
        owner=world.project_a,
    )
    # The hidden project still contributes an unnamed dependency so deletion is refused.
    assert seen == {None}
    assert rows_seen(
        owner_engine,
        _as(world.member),
        world.tenant,
        "SELECT linking_project_id FROM public.lodge_inbound_link_projects(:owner)",
        owner=world.project_a,
    ) == {None}


def test_hidden_inbound_links_still_block_project_deletion(
    engine: Engine, world: ProjectReadWorld, links: Links
) -> None:
    from sqlmodel import Session

    from backend.core.middleware.principal_context import principal_scope
    from backend.core.middleware.tenant_context import tenant_scope
    from backend.modules.ontology.foreign_inbound import ForeignLinksError, require_no_inbound_links

    with Session(engine) as session, tenant_scope(world.tenant), principal_scope(_as(world.member)):
        with pytest.raises(ForeignLinksError, match="Restricted projects"):
            require_no_inbound_links(session, world.as_project(world.project_a), action="deleted")


def test_graph_completeness_probe_requires_a_readable_project_and_frontier(
    engine: Engine, owner_engine: Engine, world: ProjectReadWorld, links: Links
) -> None:
    from sqlmodel import Session

    from backend.core.middleware.principal_context import principal_scope
    from backend.core.middleware.tenant_context import tenant_scope
    from backend.modules.permissions.data_access.store import intern_requirements
    from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
    from backend.tests.integration.access.test_project_read_access import _define_scope

    with owner_engine.connect() as connection:
        source = connection.scalar(
            text("SELECT from_entity_id FROM entity_relationships WHERE id=:edge"),
            {"edge": links.b_to_a},
        )
    probe = text(
        "SELECT lodge_graph_input_complete(:project,CAST(:frontier AS uuid[]),"
        "ARRAY[]::uuid[],'outgoing',CAST(:types AS text[]),ARRAY['accepted'],NULL)"
    )
    with tenant_scope(world.tenant), principal_scope(_as(world.member)), Session(engine) as session:
        # The member can read A, but not B; neither a real nor an invented
        # frontier may reveal whether B has any incident edges.
        for frontier in ([source], [uuid.uuid4()]):
            assert (
                session.scalar(
                    probe, {"project": world.project_b, "frontier": frontier, "types": None}
                )
                is False
            )
    with (
        tenant_scope(world.tenant),
        principal_scope(_as(world.group_member)),
        Session(engine) as session,
    ):
        assert (
            session.scalar(
                probe,
                {"project": world.project_b, "frontier": [source], "types": ["no-such-type"]},
            )
            is True
        )

    dimension, keys = _define_scope(owner_engine, world, "graph-frontier")
    with Session(owner_engine) as session:
        floor = intern_requirements(
            session,
            world.project_b,
            AccessRequirements(
                frozenset({ScopeRequirement(dimension, frozenset({keys["graph-frontier"]}))})
            ),
        )
        session.execute(
            text("UPDATE entities SET own_access_tuple_id=:floor WHERE id=:id"),
            {"floor": floor, "id": source},
        )
        session.commit()
    with (
        tenant_scope(world.tenant),
        principal_scope(_as(world.group_member)),
        Session(engine) as session,
    ):
        assert (
            session.scalar(
                probe,
                {"project": world.project_b, "frontier": [source], "types": ["no-such-type"]},
            )
            is False
        )


def test_system_worker_can_check_inbound_links_without_a_principal(
    owner_engine: Engine, world: ProjectReadWorld, links: Links
) -> None:
    with owner_engine.connect() as connection:
        rows = connection.execute(
            text(
                "SELECT linking_project_id, links FROM public.lodge_inbound_link_projects(:owner)"
            ),
            {"owner": world.project_a},
        ).all()
    assert (world.project_b, 1) in rows


def test_system_worker_tombstones_an_entity_with_foreign_inbound_links(
    owner_engine: Engine, world: ProjectReadWorld, links: Links
) -> None:
    from sqlmodel import Session

    from backend.modules.ontology.foreign_inbound import (
        inbound_links_for_entities,
        retire_with_foreign_links,
    )

    with Session(owner_engine) as session:
        target = session.execute(
            text("SELECT to_entity_id FROM entity_relationships WHERE id = :id"),
            {"id": links.b_to_a},
        ).scalar_one()
        assert (
            inbound_links_for_entities(session, [target])[target][0].project_id == world.project_b
        )
        assert retire_with_foreign_links(session, [target], actor_id=None) == 1
        retired = session.execute(
            text(
                "SELECT e.archived_at IS NOT NULL, t.reason FROM entities e "
                "JOIN entity_tombstones t ON t.entity_id = e.id WHERE e.id = :id"
            ),
            {"id": target},
        ).one()
        assert tuple(retired) == (True, "deleted_with_foreign_links")
        session.rollback()


def test_foreign_link_retirement_includes_main_member_entities(
    owner_engine: Engine, world: ProjectReadWorld, links: Links
) -> None:
    from sqlmodel import Session

    from backend.models.projects.projects import Project
    from backend.modules.ontology.foreign_inbound import retire_with_foreign_links
    from backend.tests.support.main_membership import create_branch, join_main

    with Session(owner_engine) as session:
        project = session.get(Project, world.project_a)
        branch = create_branch(session, project, "merged identity")
        target = session.execute(
            text("SELECT to_entity_id FROM entity_relationships WHERE id = :id"),
            {"id": links.b_to_a},
        ).scalar_one()
        session.execute(
            text("UPDATE entities SET project_branch_id=:branch WHERE id=:id"),
            {"branch": branch.id, "id": target},
        )
        join_main(session, project, branch)
        assert retire_with_foreign_links(session, [target], actor_id=None) == 1
        assert session.execute(
            text(
                "SELECT e.archived_at IS NOT NULL, t.reason FROM entities e "
                "JOIN entity_tombstones t ON t.entity_id=e.id WHERE e.id=:id"
            ),
            {"id": target},
        ).one() == (True, "deleted_with_foreign_links")
        session.rollback()


def test_system_worker_refuses_to_move_a_project_with_inbound_links(
    owner_engine: Engine, world: ProjectReadWorld, links: Links
) -> None:
    from sqlmodel import Session

    from backend.modules.projects.tenant_reassignment import (
        ProjectReassignmentError,
        reassign_project_tenant,
    )

    with Session(owner_engine) as session:
        with pytest.raises(ProjectReassignmentError, match="other projects link"):
            reassign_project_tenant(
                session, project_id=world.project_a, target_tenant_id=world.other_tenant
            )
        assert (
            session.execute(
                text("SELECT tenant_id FROM projects WHERE id = :id"), {"id": world.project_a}
            ).scalar_one()
            == world.tenant
        )
        session.rollback()


def test_privileged_writer_cannot_create_a_cross_tenant_link(
    owner_engine: Engine, world: ProjectReadWorld
) -> None:
    with owner_engine.begin() as connection:
        source = _insert_entity(connection, world.project_b, world.tenant)
        target = _insert_entity(connection, world.foreign, world.other_tenant)
    with pytest.raises(DBAPIError, match="another (project|tenant)"):
        with owner_engine.begin() as connection:
            _insert_edge(connection, world.project_b, world.tenant, source, target, "reaches")


def test_foreign_link_creation_waits_for_owner_project_lifecycle_lock(
    owner_engine: Engine, world: ProjectReadWorld
) -> None:
    from concurrent.futures import ThreadPoolExecutor

    with owner_engine.begin() as connection:
        source = _insert_entity(connection, world.project_b, world.tenant)
        target = _insert_entity(connection, world.project_a, world.tenant)

    def create_while_locked():
        with owner_engine.begin() as connection:
            connection.execute(text("SET LOCAL lock_timeout = '500ms'"))
            _insert_edge(connection, world.project_b, world.tenant, source, target, "reaches")

    with owner_engine.begin() as connection:
        connection.execute(
            text("SELECT id FROM projects WHERE id = :id FOR UPDATE"), {"id": world.project_a}
        )
        with ThreadPoolExecutor(max_workers=1) as executor:
            future = executor.submit(create_while_locked)
            with pytest.raises(DBAPIError, match="lock timeout"):
                future.result(timeout=10)


def test_foreign_link_creation_waits_for_endpoint_archive_lock(
    owner_engine: Engine, world: ProjectReadWorld
) -> None:
    from concurrent.futures import ThreadPoolExecutor

    with owner_engine.begin() as connection:
        source = _insert_entity(connection, world.project_b, world.tenant)
        target = _insert_entity(connection, world.project_a, world.tenant)

    def create_while_locked():
        with owner_engine.begin() as connection:
            connection.execute(text("SET LOCAL lock_timeout = '500ms'"))
            _insert_edge(connection, world.project_b, world.tenant, source, target, "reaches")

    with owner_engine.begin() as connection:
        connection.execute(
            text("SELECT id FROM entities WHERE id = :id FOR UPDATE"), {"id": target}
        )
        with ThreadPoolExecutor(max_workers=1) as executor:
            future = executor.submit(create_while_locked)
            with pytest.raises(DBAPIError, match="lock timeout"):
                future.result(timeout=10)


def test_foreign_link_creation_refuses_an_archived_endpoint(
    owner_engine: Engine, world: ProjectReadWorld
) -> None:
    with owner_engine.begin() as connection:
        source = _insert_entity(connection, world.project_b, world.tenant)
        target = _insert_entity(connection, world.project_a, world.tenant)
        connection.execute(
            text("UPDATE entities SET archived_at = now() WHERE id = :id"), {"id": target}
        )
    with pytest.raises(DBAPIError, match="archived"):
        with owner_engine.begin() as connection:
            _insert_edge(connection, world.project_b, world.tenant, source, target, "reaches")


def test_type_dependencies_hide_unreadable_project_names_and_ids(
    engine: Engine, owner_engine: Engine, world: ProjectReadWorld
) -> None:
    from sqlmodel import Session

    from backend.core.middleware.principal_context import principal_scope
    from backend.core.middleware.tenant_context import tenant_scope

    type_id = uuid.uuid4()
    with owner_engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO relationship_type_definitions "
                "(id, tenant_id, project_id, name, display_name, from_entity_type, "
                "to_entity_type, to_type_project_id, cardinality, created_at, updated_at) "
                "VALUES (:id, :tenant, :project, 'sensitive_link', 'Sensitive link', 'person', "
                "'team', :owner, 'many_to_many', now(), now())"
            ),
            {
                "id": type_id,
                "tenant": world.tenant,
                "project": world.project_b,
                "owner": world.project_a,
            },
        )
    try:
        query = text("SELECT * FROM public.lodge_entity_type_dependents(:owner, 'team')")
        with (
            Session(engine) as session,
            tenant_scope(world.tenant),
            principal_scope(_as(world.member)),
        ):
            assert session.execute(query, {"owner": world.project_a}).all() == [
                ("restricted", None, None, None)
            ]
        with (
            Session(engine) as session,
            tenant_scope(world.tenant),
            principal_scope(_as(world.stranger)),
        ):
            assert session.execute(query, {"owner": world.project_a}).all() == []
        with (
            Session(engine) as session,
            tenant_scope(world.tenant),
            principal_scope(_as(world.tenant_role_holder)),
        ):
            assert session.execute(query, {"owner": world.project_a}).all() == [
                ("relationship_type", world.project_b, type_id, "sensitive_link")
            ]
        with owner_engine.connect() as connection:
            assert connection.execute(query, {"owner": world.project_a}).all() == [
                ("relationship_type", world.project_b, type_id, "sensitive_link")
            ]
        with (
            Session(owner_engine) as session,
            tenant_scope(world.tenant),
            principal_scope(_as(world.member)),
        ):
            assert session.execute(query, {"owner": world.project_a}).all() == [
                ("restricted", None, None, None)
            ]
    finally:
        with owner_engine.begin() as connection:
            connection.execute(
                text("DELETE FROM relationship_type_definitions WHERE id = :id"), {"id": type_id}
            )
