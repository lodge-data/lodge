"""Actual edge and signed-assignment writers preserve the legacy lineage semantics."""

import uuid

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.models.assets.edges import AssetEdge
from backend.models.knowledge.entities import Entity
from backend.models.tables.data_tables import DataTable
from backend.modules.lineage.service.edges import delete_edge
from backend.modules.permissions.data_access import marking_operator as operator
from backend.tests.support.data_access import access_fixture as access_fixture
from backend.tests.support.marking_operators import _as, _setup, settle_markings


def _edge(session, f, source, target, **values):
    edge = AssetEdge(
        tenant_id=f.tenant,
        upstream_kind="entity",
        upstream_id=source,
        downstream_kind="entity",
        downstream_id=target,
        edge_type=values.pop("edge_type", "derived_from"),
        **values,
    )
    session.add(edge)
    session.flush()
    return edge.id


@pytest.mark.parametrize("edge_first", [False, True])
def test_actual_edge_and_assignment_hooks_follow_two_hops_and_stop_at_existing_cycle(
    engine,
    owner_engine,
    access_fixture,
    edge_first,
):
    f = access_fixture
    root = _setup(owner_engine, f)
    actor = uuid.UUID(f.principal.principal_id)
    with Session(owner_engine) as session:
        children = [
            Entity(
                tenant_id=f.tenant, project_id=f.project, entity_type="record", canonical_name=name
            )
            for name in ("First derived record", "Second derived record")
        ]
        session.add_all(children)
        session.flush()
        first, second = [e.id for e in children]
        if edge_first:
            _edge(session, f, root, first)
        _edge(session, f, first, second, edge_type="references")
        _edge(session, f, second, root)
        session.commit()
    with _as(engine, f) as session:
        assignment = operator.assign_marking(
            session,
            f.project,
            f.marking,
            actor,
            target_kind="entity",
            target_id=root,
            operations=["agent"],
        )
        session.commit()
    if not edge_first:
        with _as(engine, f) as session:
            _edge(session, f, root, first)
            session.commit()
    settle_markings(owner_engine)
    with Session(owner_engine) as session:
        rows = session.execute(
            text(
                "SELECT target_id,assigned_by FROM "
                "lodge_private.steward_markings WHERE project_id=:p AND "
                "removed_at IS NULL ORDER BY target_id"
            ),
            {"p": f.project},
        ).all()
        assert {target for target, _ in rows} == {root, first, second}
        assert len(rows) == 3
        assert dict(rows)[first] is None and dict(rows)[second] is None
        assert (
            session.scalar(
                text("SELECT count(*) FROM lodge_private.sealed_requirements WHERE project_id=:p"),
                {"p": f.project},
            )
            == 0
        )
    with _as(engine, f) as session:
        denied = (
            session.execute(
                text(
                    "SELECT target_id FROM "
                    "lodge_denied_access_operations(:p,'entity',CAST(:ids AS "
                    "uuid[]),'agent')"
                ),
                {"p": f.project, "ids": [first, second]},
            )
            .scalars()
            .all()
        )
        assert set(denied) == {first, second}
        operator.remove_marking_assignment(
            session, f.project, uuid.UUID(assignment["id"]), actor, key_id=f.marking
        )
        session.commit()
    settle_markings(owner_engine)
    with Session(owner_engine) as session:
        assert (
            session.scalar(
                text(
                    "SELECT count(*) FROM lodge_private.steward_markings WHERE "
                    "project_id=:p AND removed_at IS NULL"
                ),
                {"p": f.project},
            )
            == 0
        )


def test_locator_mapping_and_non_record_endpoint_do_not_widen_propagation(
    engine, owner_engine, access_fixture
):
    f = access_fixture
    root = _setup(owner_engine, f)
    actor = uuid.UUID(f.principal.principal_id)
    with Session(owner_engine) as session:
        children = [
            Entity(
                tenant_id=f.tenant,
                project_id=f.project,
                entity_type="record",
                canonical_name=name,
                properties={"mapped": "Complete mapped value", "public": "Unrelated value"},
            )
            for name in ("Exact field", "Unrelated field")
        ]
        session.add_all(children)
        session.flush()
        first, unrelated = [e.id for e in children]
        _edge(
            session,
            f,
            root,
            first,
            locator={"property": "secret"},
            downstream_locator={"column": "mapped"},
        )
        _edge(session, f, root, unrelated, locator={"property": "different"})
        table = DataTable(
            tenant_id=f.tenant,
            project_id=f.project,
            display_name="Unrelated table kind",
            pg_table_name=f"marking_{uuid.uuid4().hex}",
            columns=[],
        )
        session.add(table)
        session.flush()
        session.add(
            AssetEdge(
                tenant_id=f.tenant,
                upstream_kind="entity",
                upstream_id=root,
                downstream_kind="datatable",
                downstream_id=table.id,
                edge_type="references",
            )
        )
        session.commit()

    with _as(engine, f) as session:
        assignment = operator.assign_marking(
            session,
            f.project,
            f.marking,
            actor,
            target_kind="entity",
            target_id=root,
            property_name="secret",
            operations=["agent"],
        )
        session.commit()
    settle_markings(owner_engine)
    with Session(owner_engine) as session:
        rows = session.execute(
            text(
                "SELECT target_kind,target_id,property_name FROM "
                "lodge_private.steward_markings WHERE project_id=:p AND "
                "removed_at IS NULL"
            ),
            {"p": f.project},
        ).all()
        assert set(rows) == {("entity", root, "secret"), ("entity", first, "mapped")}
    with _as(engine, f) as session:
        denied = (
            session.execute(
                text(
                    "SELECT property_name FROM "
                    "lodge_denied_access_operations(:p,'entity',ARRAY[CAST(:id "
                    "AS uuid)],'agent')"
                ),
                {"p": f.project, "id": first},
            )
            .scalars()
            .all()
        )
        assert denied == ["mapped"]
        operator.remove_marking_assignment(
            session, f.project, uuid.UUID(assignment["id"]), actor, key_id=f.marking
        )
        session.commit()
    settle_markings(owner_engine)


def test_repeated_diamonds_are_bounded_and_alternate_paths_survive(
    engine, owner_engine, access_fixture
):
    f = access_fixture
    root = _setup(owner_engine, f)
    actor = uuid.UUID(f.principal.principal_id)
    with Session(owner_engine) as session:
        nodes = [
            Entity(
                tenant_id=f.tenant,
                project_id=f.project,
                entity_type="record",
                canonical_name=f"Diamond node {i}",
            )
            for i in range(36)
        ]
        session.add_all(nodes)
        session.flush()
        previous = root
        edge_ids = []
        for offset in range(0, len(nodes), 3):
            left, right, joined = [n.id for n in nodes[offset : offset + 3]]
            edge_ids.extend(
                [
                    _edge(session, f, previous, left),
                    _edge(session, f, previous, right),
                    _edge(session, f, left, joined),
                    _edge(session, f, right, joined),
                ]
            )
            previous = joined
        _edge(session, f, previous, root)
        leaf = previous
        next_left = nodes[3].id
        session.commit()
    with _as(engine, f) as session:
        assignment = operator.assign_marking(
            session,
            f.project,
            f.marking,
            actor,
            target_kind="entity",
            target_id=root,
            operations=["agent"],
        )
        session.commit()
    settle_markings(owner_engine)
    with Session(owner_engine) as session:
        params = {"p": f.project, "root": uuid.UUID(assignment["id"])}
        assert (
            session.scalar(
                text(
                    "SELECT count(*) FROM "
                    "lodge_private.marking_source_provenance WHERE "
                    "root_source_id=:root"
                ),
                params,
            )
            <= len(edge_ids) + 1
        )
        # Follow the actual chosen primary parent, independent of random edge
        # UUID ordering, so withholding replay always breaks this proof.
        removed_edge = session.scalar(
            text(
                "SELECT parent.source_edge_id FROM "
                "lodge_private.marking_source_provenance child JOIN "
                "lodge_private.marking_source_provenance parent ON "
                "parent.source_id=child.parent_source_id JOIN "
                "lodge_private.steward_markings a ON a.id=child.source_id "
                "WHERE a.target_id=:target AND a.removed_at IS NULL"
            ),
            {"target": next_left},
        )
        assert removed_edge in (edge_ids[2], edge_ids[3])
    with _as(engine, f) as session:
        operator.assign_marking(
            session,
            f.project,
            f.marking,
            actor,
            target_kind="entity",
            target_id=root,
            operations=["export"],
        )
        session.commit()
        settle_markings(owner_engine)
        assert session.execute(
            text(
                "SELECT target_id FROM "
                "lodge_denied_access_operations(:p,'entity',ARRAY[CAST(:id "
                "AS uuid)],'export')"
            ),
            {"p": f.project, "id": leaf},
        ).scalars().all() == [leaf]
        # Remove one incoming edge of the first join. The other complete path
        # must restore its downstream sources once the worker settles.
        edge = session.get(AssetEdge, removed_edge)
        assert edge is not None
        delete_edge(session, edge)
        session.commit()
        settle_markings(owner_engine)
        assert session.execute(
            text(
                "SELECT target_id FROM "
                "lodge_denied_access_operations(:p,'entity',ARRAY[CAST(:id "
                "AS uuid)],'agent')"
            ),
            {"p": f.project, "id": leaf},
        ).scalars().all() == [leaf]
        operator.remove_marking_assignment(
            session, f.project, uuid.UUID(assignment["id"]), actor, key_id=f.marking
        )
        session.commit()
    settle_markings(owner_engine)
    with Session(owner_engine) as session:
        assert (
            session.scalar(
                text(
                    "SELECT count(*) FROM lodge_private.steward_markings WHERE "
                    "project_id=:p AND removed_at IS NULL"
                ),
                {"p": f.project},
            )
            == 0
        )
