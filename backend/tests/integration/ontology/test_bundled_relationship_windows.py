"""Bundled tabular relationships appear in every canonical relationship window.

A mapping in ``bundled`` ledger mode publishes relationships only as
``tabular_relationship_bundles`` observations and writes no
``entity_relationships`` row. The entity window, the batch window, the project
list and their ``valid_at`` / ``relationship_type`` filters must treat those
logical edges exactly like stored rows: outgoing from the bundle source,
incoming to a bundled target, one row per relationship id, stored row first.

The shared fixture seeds, on one source entity:

* ``overlap``  source -> target, ``plays``: a stored row valid from 1990 that
  two bundle rows also observe (2026-01..02 and 2026-02..03);
* ``bundled``  source -> other, ``plays``: bundle observations only, valid
  from 2026-01-01 and 2026-02-01 with no end;
* ``physical`` target -> other, ``knows``: a stored row with no interval.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.projects.projects import Project
from backend.modules.ontology.read_models.entity_windows import (
    relationship_read_model_window_for_entity,
    relationship_read_model_windows_for_entities,
)
from backend.modules.ontology.read_models.revision import (
    canonical_relationship_rows_for_project,
    canonical_relationship_window_for_entity,
)
from backend.modules.ontology.read_models.revision_entity_relationship_windows import (
    canonical_relationship_windows_for_entities,
)
from backend.tests.integration.network.network_bundled_fixtures import _seed

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


@pytest.fixture
def world(db_session: Session, project: Project) -> dict[str, uuid.UUID]:
    source, target, other, overlap, physical, bundled_id = _seed(db_session, project, None)
    return {
        "source": source.id,
        "target": target.id,
        "other": other.id,
        "overlap": overlap.id,
        "physical": physical.id,
        "bundled": bundled_id,
    }


def _ids(rows) -> set[uuid.UUID]:
    return {row.relationship_id for row in rows}


def test_entity_window_returns_bundled_edges_outgoing_and_incoming(
    db_session: Session, project: Project, world: dict[str, uuid.UUID]
) -> None:
    windows = canonical_relationship_windows_for_entities(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_ids=[world["source"], world["other"], world["target"]],
        limit_per_entity=10,
    )
    source = windows[world["source"]]
    assert _ids(source.rows) == {world["overlap"], world["bundled"]}
    assert source.total == 2, "two bundle rows observing one edge collapse to one row"
    bundled = next(row for row in source.rows if row.relationship_id == world["bundled"])
    assert (bundled.canonical_from_entity_id, bundled.canonical_to_entity_id) == (
        world["source"],
        world["other"],
    )

    other = windows[world["other"]]
    assert _ids(other.rows) == {world["bundled"], world["physical"]}, (
        "a bundled target sees the edge as incoming"
    )
    assert other.total == 2

    target = windows[world["target"]]
    assert _ids(target.rows) == {world["overlap"], world["physical"]}
    assert target.total == 2


def test_entity_window_honours_as_of_per_bundled_observation(
    db_session: Session, world: dict[str, uuid.UUID]
) -> None:
    def rows_at(entity: str, as_of: datetime) -> set[uuid.UUID]:
        _, rows, total = canonical_relationship_window_for_entity(
            db_session, world[entity], limit=10, as_of=as_of
        )
        assert total == len(rows)
        return _ids(rows)

    # Before any bundled observation: only the stored 1990 row survives.
    assert rows_at("source", datetime(2025, 6, 1, tzinfo=UTC)) == {world["overlap"]}
    # Inside the first bundled observation window.
    assert rows_at("source", datetime(2026, 1, 15, tzinfo=UTC)) == {
        world["overlap"],
        world["bundled"],
    }
    # Open-ended bundled observations keep holding; the incoming side agrees.
    assert rows_at("other", datetime(2030, 1, 1, tzinfo=UTC)) == {
        world["bundled"],
        world["physical"],
    }
    assert rows_at("other", datetime(2025, 6, 1, tzinfo=UTC)) == {world["physical"]}
    # An observation is active at its own instant: the lower bound is inclusive,
    # so a point-in-time observation (a game on its date) shows on that date.
    first_observation = datetime(2026, 1, 1, tzinfo=UTC)
    assert world["bundled"] in rows_at("source", first_observation)
    assert world["bundled"] not in rows_at("source", datetime(2025, 12, 31, 23, 59, 59, tzinfo=UTC))


def test_entity_window_returns_relationships_overlapping_a_range(
    db_session: Session, world: dict[str, uuid.UUID]
) -> None:
    _, rows, total = canonical_relationship_window_for_entity(
        db_session,
        world["source"],
        limit=10,
        valid_from=datetime(2026, 1, 15, tzinfo=UTC),
        valid_to=datetime(2026, 1, 20, tzinfo=UTC),
    )

    assert _ids(rows) == {world["overlap"], world["bundled"]}
    assert total == 2


@pytest.mark.parametrize("entity", ["source", "target", "other"])
@pytest.mark.parametrize("relationship_type", [None, "plays", "knows", "absent"])
@pytest.mark.parametrize("year", [2025, 2026, 2030])
def test_bounded_bundle_prefilter_preserves_endpoint_type_and_time(
    db_session: Session,
    project: Project,
    world: dict[str, uuid.UUID],
    entity: str,
    relationship_type: str | None,
    year: int,
) -> None:
    instant = datetime(year, 1, 15, tzinfo=UTC)
    edges = [("overlap", "source", "target", "plays"), ("physical", "target", "other", "knows")]
    if year >= 2026:
        edges.append(("bundled", "source", "other", "plays"))
    expected = {
        world[edge]
        for edge, source, target, kind in edges
        if entity in (source, target) and relationship_type in (None, kind)
    }
    window = canonical_relationship_windows_for_entities(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_ids=[world[entity]],
        limit_per_entity=100,
        relationship_type=relationship_type,
        as_of=instant,
    )[world[entity]]
    assert _ids(window.rows) == expected
    assert window.total == len(expected)


def test_entity_window_pages_and_filters_bundled_edges(
    db_session: Session, world: dict[str, uuid.UUID]
) -> None:
    _, first, total = canonical_relationship_window_for_entity(
        db_session, world["source"], limit=1, offset=0
    )
    _, second, second_total = canonical_relationship_window_for_entity(
        db_session, world["source"], limit=1, offset=1
    )
    _, past_end, past_total = canonical_relationship_window_for_entity(
        db_session, world["source"], limit=1, offset=5
    )
    assert total == second_total == past_total == 2
    assert len(first) == len(second) == 1
    assert _ids(first) | _ids(second) == {world["overlap"], world["bundled"]}
    assert past_end == []

    _, plays, plays_total = canonical_relationship_window_for_entity(
        db_session, world["source"], relationship_type="plays"
    )
    assert _ids(plays) == {world["overlap"], world["bundled"]} and plays_total == 2
    _, knows, knows_total = canonical_relationship_window_for_entity(
        db_session, world["other"], relationship_type="knows"
    )
    assert _ids(knows) == {world["physical"]} and knows_total == 1


def test_mapping_type_prefilter_keeps_nonfirst_slots_and_filters_exact_observations(
    db_session: Session, project: Project, world: dict[str, uuid.UUID]
) -> None:
    from sqlmodel import select

    from backend.models.knowledge.tabular_relationship_bundles import TabularRelationshipBundle
    from backend.models.tables.tabular_ontology import TabularOntologyMapping

    bundles = db_session.exec(
        select(TabularRelationshipBundle).where(
            TabularRelationshipBundle.source_entity_id == world["source"]
        )
    ).all()
    assert bundles
    mapping = db_session.get(TabularOntologyMapping, bundles[0].mapping_id)
    assert mapping is not None
    mapping.mapping_config = {
        **mapping.mapping_config,
        "relationship_mappings": [
            {"relationship_type": "unrelated"},
            {"relationship_type": "plays"},
        ],
    }
    for bundle in bundles:
        bundle.mapping_ordinals = [1] * len(bundle.mapping_ordinals)
    db_session.commit()

    for kind, expected in [("plays", {world["overlap"], world["bundled"]}), ("unrelated", set())]:
        windows = canonical_relationship_windows_for_entities(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_ids=[world["source"], world["other"]],
            limit_per_entity=100,
            relationship_type=kind,
        )
        assert _ids(windows[world["source"]].rows) == expected
        assert windows[world["source"]].total == len(expected)
        assert _ids(windows[world["other"]].rows) == expected - {world["overlap"]}


@pytest.mark.parametrize("configured", [False, True])
def test_physical_only_type_does_not_scan_bundles(
    db_session: Session, project: Project, world: dict[str, uuid.UUID], configured: bool
) -> None:
    from sqlalchemy import event

    if configured:
        from backend.models.tables.tabular_ontology import TabularOntologyMapping
        from backend.tests.integration.ontology.test_relationship_bundle_publisher import _run

        run = _run(db_session, project)
        mapping = db_session.get(TabularOntologyMapping, run.mapping_id)
        mapping.mapping_config = {
            **mapping.mapping_config,
            "relationship_mappings": [{"relationship_type": "knows"}],
        }
        db_session.add(mapping)
        db_session.flush()
    plans = []
    connection = db_session.connection()

    def explain(connection, cursor, statement, parameters, context, executemany):
        if "total_relationships" in statement:
            cursor.execute("EXPLAIN (ANALYZE, FORMAT JSON) " + statement, parameters)
            plans.append(cursor.fetchone()[0][0]["Plan"])

    event.listen(connection, "before_cursor_execute", explain)
    try:
        windows = canonical_relationship_windows_for_entities(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_ids=[world["target"], world["other"]],
            limit_per_entity=100,
            relationship_type="knows",
        )
    finally:
        event.remove(connection, "before_cursor_execute", explain)
    assert all(_ids(window.rows) == {world["physical"]} for window in windows.values())
    assert len(plans) == 1
    pending = plans.copy()
    while pending:
        node = pending.pop()
        assert node.get("Subplan Name") != "CTE endpoint_identities", (
            "bounded reads must preserve parameterized endpoint lookups"
        )
        if (
            node.get("Relation Name") == "tabular_relationship_bundles"
            and node.get("Alias") == "bundle"
        ):
            assert node["Actual Loops"] == 0, node
        pending.extend(node.get("Plans", []))


def test_project_read_resolves_each_distinct_endpoint_once(
    db_session: Session, project: Project, world: dict[str, uuid.UUID]
) -> None:
    from sqlalchemy import event

    plans = []
    connection = db_session.connection()

    def explain(connection, cursor, statement, parameters, context, executemany):
        if "candidate_relationships AS" in statement:
            cursor.execute("EXPLAIN (ANALYZE, FORMAT JSON) " + statement, parameters)
            plans.append(cursor.fetchone()[0][0]["Plan"])

    event.listen(connection, "before_cursor_execute", explain)
    try:
        rows = canonical_relationship_rows_for_project(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            limit=100,
        )
    finally:
        event.remove(connection, "before_cursor_execute", explain)
    assert _ids(rows) == {world["overlap"], world["physical"], world["bundled"]}
    assert len(plans) == 1
    pending = plans.copy()
    identities = []
    while pending:
        node = pending.pop()
        if node.get("Subplan Name") == "CTE endpoint_identities":
            identities.append(node)
        pending.extend(node.get("Plans", []))
    assert len(identities) == 1
    assert identities[0]["Actual Rows"] == 3
    assert identities[0]["Actual Loops"] == 1


def test_read_model_window_hydrates_bundled_edges_with_stored_row_shape(
    db_session: Session, project: Project, world: dict[str, uuid.UUID]
) -> None:
    window = relationship_read_model_window_for_entity(db_session, world["source"])
    assert window.meta() == {"limit": 250, "returned": 2, "has_more": False, "total": 2}
    by_id = {row["id"]: row for row in window.rows}
    bundled = by_id[str(world["bundled"])]
    stored = by_id[str(world["overlap"])]
    assert set(bundled) == set(stored), "bundled rows carry every field stored rows carry"
    assert bundled["relationship_type"] == "plays"
    assert bundled["direction"] == "outgoing"
    assert bundled["entity_id"] == str(world["other"])
    assert bundled["review_status"] == "accepted"
    assert bundled["valid_from"] == datetime(2026, 1, 1, tzinfo=UTC)
    assert bundled["valid_to"] is None
    assert bundled["evidence_count"] == 2, "one evidence row per observing source row"
    assert stored["valid_from"] == datetime(1990, 1, 1, tzinfo=UTC), "stored row wins"

    batch = relationship_read_model_windows_for_entities(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_ids=[world["other"]],
        limit_per_entity=1,
        relationship_type="plays",
    )[world["other"]]
    assert batch.meta() == {"limit": 1, "returned": 1, "has_more": False, "total": 1}
    assert batch.rows[0]["id"] == str(world["bundled"])
    assert batch.rows[0]["direction"] == "incoming"


def test_project_rows_include_bundled_edges_once(
    db_session: Session, project: Project, world: dict[str, uuid.UUID]
) -> None:
    rows = canonical_relationship_rows_for_project(
        db_session, project_id=project.id, tenant_id=project.tenant_id, limit=10
    )
    ids = [row.relationship_id for row in rows]
    assert sorted(map(str, ids)) == sorted(
        map(str, {world["overlap"], world["bundled"], world["physical"]})
    )
    assert len(ids) == len(set(ids))
    filtered = canonical_relationship_rows_for_project(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        limit=10,
        to_entity_id=world["other"],
        relationship_type="plays",
    )
    assert _ids(filtered) == {world["bundled"]}


def test_relationship_routes_serve_bundled_edges(
    admin_client: TestClient, project: Project, world: dict[str, uuid.UUID]
) -> None:
    detail = admin_client.get(
        f"/api/ontology/entities/{world['other']}/relationships",
        params={"project_id": str(project.id), "valid_at": "2026-03-01T00:00:00Z"},
    )
    assert detail.status_code == 200, detail.text
    body = detail.json()
    assert {row["id"] for row in body["relationships"]} == {
        str(world["bundled"]),
        str(world["physical"]),
    }
    assert body["relationships_window"]["total"] == 2

    ranged = admin_client.get(
        f"/api/ontology/entities/{world['source']}/relationships",
        params={
            "project_id": str(project.id),
            "valid_from": "2026-01-15T00:00:00Z",
            "valid_to": "2026-01-20T00:00:00Z",
        },
    )
    assert ranged.status_code == 200, ranged.text
    assert {row["id"] for row in ranged.json()["relationships"]} == {
        str(world["overlap"]),
        str(world["bundled"]),
    }
    assert ranged.json()["valid_from"].startswith("2026-01-15")
    assert ranged.json()["valid_to"].startswith("2026-01-20")

    batch = admin_client.post(
        "/api/ontology/entities/relationships/batch",
        params={"project_id": str(project.id)},
        json={"entity_ids": [str(world["source"])], "limit_per_entity": 1},
    )
    assert batch.status_code == 200, batch.text
    item = batch.json()["items"][0]
    assert item["relationships_window"] == {
        "limit": 1,
        "returned": 1,
        "has_more": True,
        "total": 2,
    }

    ranged_batch = admin_client.post(
        "/api/ontology/entities/relationships/batch",
        params={"project_id": str(project.id)},
        json={
            "entity_ids": [str(world["source"])],
            "valid_from": "2026-01-15T00:00:00Z",
            "valid_to": "2026-01-20T00:00:00Z",
        },
    )
    assert ranged_batch.status_code == 200, ranged_batch.text
    ranged_body = ranged_batch.json()
    assert ranged_body["valid_from"].startswith("2026-01-15")
    assert ranged_body["valid_to"].startswith("2026-01-20")

    listing = admin_client.get(
        "/api/ontology/relationships",
        params={"project_id": str(project.id), "relationship_type": "plays", "limit": 10},
    )
    assert listing.status_code == 200, listing.text
    assert {row["id"] for row in listing.json()} == {
        str(world["overlap"]),
        str(world["bundled"]),
    }


def test_summary_batch_keeps_canonical_windows_without_loading_evidence(
    admin_client: TestClient, project: Project, world: dict[str, uuid.UUID], monkeypatch
) -> None:
    from backend.modules.ontology.read_models import entity_windows

    body = {
        "entity_ids": [str(world["source"]), str(world["other"])],
        "relationship_type": "plays",
        "valid_at": "2026-01-15T00:00:00Z",
        "limit_per_entity": 1,
    }
    url = "/api/ontology/entities/relationships/batch"
    full = admin_client.post(url, params={"project_id": str(project.id)}, json=body)
    assert full.status_code == 200, full.text

    def no_evidence(*args, **kwargs):
        raise AssertionError("Summary batches must not hydrate contribution evidence")

    monkeypatch.setattr(entity_windows, "relationship_evidence_by_id", no_evidence)
    summary = admin_client.post(
        url, params={"project_id": str(project.id)}, json={**body, "view": "summary"}
    )
    assert summary.status_code == 200, summary.text
    for compact, detailed in zip(summary.json()["items"], full.json()["items"], strict=True):
        assert compact["relationships_window"] == detailed["relationships_window"]
        for row, original in zip(compact["relationships"], detailed["relationships"], strict=True):
            assert row == {key: original[key] for key in row}
            assert {
                "id",
                "from_entity_id",
                "to_entity_id",
                "relationship_type",
                "valid_from",
                "valid_to",
            } <= row.keys()
            assert (
                not {"properties", "evidence", "source", "lineage", "locators", "review"}
                & row.keys()
            )
    invalid = admin_client.post(
        url, params={"project_id": str(project.id)}, json={**body, "view": "brief"}
    )
    assert invalid.status_code == 422
