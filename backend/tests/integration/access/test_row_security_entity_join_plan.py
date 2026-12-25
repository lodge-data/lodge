"""Each computed-key shape that joins ``entities`` stays a primary-key probe.

The runtime role reads ``entities`` through row security, where
``id = COALESCE(...)`` can only be a filter over every visible row. These are
the key shapes the accepted-candidate, read-model fold, record-access and
branch merge statements use; each must return the old join's rows by index.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.db.row_security_joins import row_security_from, row_security_join
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.tests.support.query_plans import (
    analyze_as_owner,
    plan_nodes,
    seed_filler_entities,
)

_FILLER = 2_000


@pytest.fixture
def three_entities(db_session: Session, project: Project) -> list[uuid.UUID]:
    seed_filler_entities(db_session, project.id, project.tenant_id, _FILLER)
    entities = [
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="organization",
            canonical_name=f"Entity {i}",
        )
        for i in range(3)
    ]
    db_session.add_all(entities)
    db_session.commit()
    analyze_as_owner(db_session, "entities")
    return [entity.id for entity in entities]


def _leaky_join(alias: str, keys: str) -> str:
    return f"JOIN entities {alias} ON {alias}.id = COALESCE({keys})"


def _decision_keys(join: str) -> str:
    # accepted_candidates and the record-access overlay: a key with a fallback.
    return f"""
        SELECT winner.id FROM (VALUES
            (CAST(:a AS uuid), CAST(NULL AS uuid)),
            (NULL, CAST(:b AS uuid)),
            (CAST(:c AS uuid), CAST(:a AS uuid))
        ) decision(winner_entity_id, source_entity_id)
        {join}
    """


def _full_outer_keys(join: str) -> str:
    # revision_read_model_apply: the fold target is either side of a full join.
    return f"""
        SELECT entity_row.id
        FROM (VALUES (CAST(:a AS uuid)), (CAST(:b AS uuid))) fill(canonical_entity_id)
        FULL OUTER JOIN (VALUES (CAST(:b AS uuid)), (CAST(:c AS uuid)))
            alias_fill(canonical_entity_id)
          ON alias_fill.canonical_entity_id = fill.canonical_entity_id
        {join}
    """


def _keeper_keys(from_item: str) -> str:
    # merge_resolution_history and bulk graph checks: a correlated existence probe.
    return f"""
        SELECT target.keeper_entity_id FROM (VALUES
            (CAST(:a AS uuid), CAST(NULL AS uuid)),
            (CAST(:d AS uuid), CAST(:b AS uuid)),
            (CAST(:d AS uuid), CAST(NULL AS uuid))
        ) target(keeper_entity_id, logical_id)
        WHERE EXISTS (SELECT 1 FROM {from_item})
    """


_DECISION = "decision.winner_entity_id, decision.source_entity_id"
_FOLD = "fill.canonical_entity_id, alias_fill.canonical_entity_id"
_KEEPER = "target.logical_id, target.keeper_entity_id"
_SHAPES = {
    "fallback_key": (
        _decision_keys,
        _leaky_join("winner", _DECISION),
        row_security_join("entities", "winner", _DECISION),
    ),
    "full_outer_key": (
        _full_outer_keys,
        _leaky_join("entity_row", _FOLD),
        row_security_join("entities", "entity_row", _FOLD),
    ),
    "existence_probe": (
        _keeper_keys,
        f"entities entity WHERE entity.id = COALESCE({_KEEPER})",
        row_security_from("entities", "entity", _KEEPER),
    ),
}


@pytest.mark.parametrize("shape", sorted(_SHAPES))
def test_computed_key_join_returns_the_same_rows_by_primary_key(
    db_session: Session, three_entities: list[uuid.UUID], shape: str
) -> None:
    build, leaky, probed = _SHAPES[shape]
    a, b, c = three_entities
    params = {"a": a, "b": b, "c": c, "d": uuid.uuid4()}

    def run(fragment: str) -> tuple[list, list[dict]]:
        sql = build(fragment)
        rows = sorted(db_session.execute(text(sql), params).scalars().all())
        plan = db_session.execute(text("EXPLAIN (FORMAT JSON) " + sql), params).scalar_one()
        scans = [
            node for node in plan_nodes(plan[0]["Plan"]) if node.get("Relation Name") == "entities"
        ]
        return rows, scans

    leaky_rows, leaky_scans = run(leaky)
    probed_rows, probed_scans = run(probed)

    assert probed_rows == leaky_rows
    assert probed_rows, "the shape must actually match entities"
    # The old form is the regression this guards: under row security it scans.
    assert any(node["Node Type"] == "Seq Scan" for node in leaky_scans), leaky_scans
    assert probed_scans, probed_scans
    assert all(node.get("Index Name") == "entities_pkey" for node in probed_scans), probed_scans
