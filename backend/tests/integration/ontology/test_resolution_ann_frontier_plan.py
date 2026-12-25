"""Keep canonical-frontier filtering ahead of per-source vector searches."""

from __future__ import annotations

import random
from typing import Any

import pytest
from sqlalchemy import event, text
from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_embeddings import EntityEmbedding
from backend.models.knowledge.identity_resolution import (
    EntityGraphRevision,
    EntityGraphRevisionMembership,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.candidates.postgres_ann import (
    postgres_embedding_neighbors,
)
from backend.modules.ontology.identity_resolution.type_scope import TypeCandidateScope

pytestmark = pytest.mark.integration
MODEL = "frontier-plan-fixture"


def _plan_nodes(node: dict[str, Any]):
    yield node
    for child in node.get("Plans", []):
        yield from _plan_nodes(child)


@pytest.mark.parametrize("empty_frontier", [False, True])
def test_searches_only_selected_canonical_sources_without_changing_vectors(
    db_session: Session, project: Project, empty_frontier: bool
) -> None:
    rng = random.Random(7)
    entities = [
        Entity(
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_type="person",
            canonical_name=f"Source {index}",
        )
        for index in range(64)
    ]
    db_session.add_all(entities)
    db_session.flush()
    for index, entity in enumerate(entities):
        db_session.add(
            EntityEmbedding(
                project_id=project.id,
                tenant_id=project.tenant_id,
                entity_id=entity.id,
                entity_type_name="person",
                model_version=MODEL,
                rendered_hash=f"{index:064x}",
                embedding=[1.0] + [rng.uniform(-0.008, 0.008) for _ in range(1023)],
            )
        )
    revision = EntityGraphRevision(
        project_id=project.id, tenant_id=project.tenant_id, revision_number=1, status="active"
    )
    db_session.add(revision)
    db_session.flush()
    db_session.add(
        EntityGraphRevisionMembership(
            project_id=project.id,
            tenant_id=project.tenant_id,
            revision_id=revision.id,
            canonical_entity_id=entities[0].id,
            member_entity_id=entities[1].id,
            membership_status="merged",
        )
    )
    db_session.flush()
    captured = []

    def record(_connection, _cursor, statement, parameters, _context, _executemany):
        if statement.lstrip().startswith("WITH RECURSIVE"):
            captured.append((statement, parameters))

    connection = db_session.connection()
    event.listen(connection, "before_cursor_execute", record)
    try:
        rows = postgres_embedding_neighbors(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            model_version=MODEL,
            scope=TypeCandidateScope(False, ("person",), (), False),
            active_revision_id=revision.id,
            safety_cap=4,
            max_distance=0.5,
            shard_count=1,
            shard_index=0,
            source_frontier_entity_ids=set() if empty_frontier else {entities[0].id},
            ivfflat_probes=None,
        )
    finally:
        event.remove(connection, "before_cursor_execute", record)

    assert len(captured) == 1
    statement, parameters = captured[0]
    expected_sources = set() if empty_frontier else {entities[0].id, entities[1].id}
    assert {row.left_id for row in rows} == expected_sources
    assert all(row.left_canonical_id == entities[0].id for row in rows)
    assert len(rows) == len(expected_sources) * 4

    # Compare against the same search over stored vectors, with no copy/cast.
    baseline = connection.exec_driver_sql(
        statement.replace("a.embedding::real[]::vector AS embedding", "a.embedding"),
        parameters,
    ).all()
    assert sorted(tuple(row) for row in rows) == sorted(tuple(row) for row in baseline)
    assert db_session.execute(
        text(
            "SELECT bool_and(embedding = embedding::real[]::vector) "
            "FROM entity_embeddings WHERE model_version = :model"
        ),
        {"model": MODEL},
    ).scalar_one() is True

    # This is the actual caller's PostgreSQL plan, not a standalone helper query.
    plan = connection.exec_driver_sql(
        "EXPLAIN (ANALYZE, FORMAT JSON) " + statement, parameters
    ).scalar_one()[0]["Plan"]
    nodes = list(_plan_nodes(plan))
    source_scans = [node for node in nodes if node.get("CTE Name") == "source_embeddings"]
    assert len(source_scans) == 1
    assert source_scans[0]["Actual Rows"] == len(expected_sources)
    searches = [node for node in nodes if node["Node Type"] == "Limit"]
    assert len(searches) == 1
    assert searches[0]["Actual Loops"] == len(expected_sources)
