"""The private generation walker deduplicates states without path/depth caps."""

import time
import uuid

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.tests.support.data_access import access_fixture as access_fixture
from backend.tests.support.legacy_markings import seed_tenant


@pytest.mark.parametrize("shape", ["deep", "diamonds"])
def test_generation_walk_preserves_complete_large_graph_without_self_support(
    owner_engine, access_fixture, shape, record_property
):
    f = access_fixture
    count = 10_050 if shape == "deep" else 53
    nodes = [uuid.uuid4() for _ in range(count)]
    edges = (
        list(zip(nodes, nodes[1:], strict=False))
        if shape == "deep"
        else [
            (source, target)
            for layer in range(13)
            for source in ([nodes[0]] if layer == 0 else nodes[layer * 4 - 3 : layer * 4 + 1])
            for target in nodes[layer * 4 + 1 : layer * 4 + 5]
        ]
    )
    edges.append((nodes[-1], nodes[0]))
    source_id = uuid.uuid4()
    with Session(owner_engine) as session:
        seed_tenant(session, f)
        session.execute(
            text(
                "INSERT INTO entities(id,tenant_id,project_id,entity_type,"
                "canonical_name,created_at,updated_at) "
                "SELECT id,:tenant,:project,'record','Complete generation node',now(),now() "
                "FROM unnest(CAST(:ids AS uuid[])) id"
            ),
            {"tenant": f.tenant, "project": f.project, "ids": nodes},
        )
        session.execute(
            text(
                "INSERT INTO asset_edges(id,tenant_id,upstream_kind,upstream_id,"
                "downstream_kind,downstream_id,edge_type) "
                "SELECT gen_random_uuid(),:tenant,'entity',source,'entity',target,'references' "
                "FROM unnest(CAST(:sources AS uuid[]),CAST(:targets AS uuid[])) pair(source,target)"
            ),
            {
                "tenant": f.tenant,
                "sources": [a for a, b in edges],
                "targets": [b for a, b in edges],
            },
        )
        session.execute(
            text(
                "INSERT INTO lodge_private.steward_markings(id,project_id,key_id,"
                "target_kind,target_id,operations,assigned_by) "
                "VALUES(:id,:project,:key,'entity',:root,ARRAY['agent'],:actor)"
            ),
            {
                "id": source_id,
                "project": f.project,
                "key": f.marking,
                "root": nodes[0],
                "actor": uuid.UUID(f.principal.principal_id),
            },
        )
        session.execute(
            text("SELECT lodge_private.register_marking_parent(:id)"), {"id": source_id}
        )
        session.execute(text("SET LOCAL statement_timeout='20s'"))
        started = time.monotonic()
        result = session.execute(
            text(
                "SELECT count(DISTINCT target_id),count(*),"
                "count(DISTINCT edge_id) FROM lodge_private.marking_generation_walk(:id)"
            ),
            {"id": source_id},
        ).one()
        elapsed = time.monotonic() - started
        record_property("graph_shape", shape)
        record_property("complete_nodes", count)
        record_property("walk_states", result[1])
        record_property("walk_seconds", elapsed)
        assert result[0] == count and result[2] == len(edges)
        assert result[1] == 2 * (len(edges) + 1)
        assert elapsed < 20
        if shape == "diamonds":
            source, target = edges[21]
            session.execute(
                text("DELETE FROM asset_edges WHERE upstream_id=:source AND downstream_id=:target"),
                {"source": source, "target": target},
            )
            remaining = session.execute(
                text(
                    "SELECT count(DISTINCT target_id),count(DISTINCT edge_id) "
                    "FROM lodge_private.marking_generation_walk(:id)"
                ),
                {"id": source_id},
            ).one()
            assert remaining[0] == count and remaining[1] == len(edges) - 1
        session.execute(
            text(
                "UPDATE lodge_private.steward_markings SET removed_at=clock_timestamp() "
                "WHERE id=:id"
            ),
            {"id": source_id},
        )
        assert (
            session.scalar(
                text("SELECT count(*) FROM lodge_private.marking_generation_walk(:id)"),
                {"id": source_id},
            )
            == 0
        )
        assert (
            session.scalar(
                text(
                    "SELECT has_function_privilege('lodge_app',"
                    "'lodge_private.access_lineage_next(uuid,text,uuid,text)','EXECUTE')"
                )
            )
            is False
        )
        session.rollback()
