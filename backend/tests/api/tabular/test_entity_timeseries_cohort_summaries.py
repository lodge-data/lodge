"""Cohort summary reads preserve visibility, caching, and projection boundaries."""

import uuid
from datetime import UTC, datetime

import pytest

from backend.api.ontology import (
    entity_cohort,
    entity_cohort_page,
    entity_cohort_sources,
    entity_hydration,
)
from backend.config import settings
from backend.core.middleware.principal_context import AccessPrincipal
from backend.modules.ontology.entity_visibility import EntityVisibility
from backend.modules.ontology.timeseries import summary_projection_wait
from backend.modules.ontology.timeseries.cohort import CohortSource
from backend.modules.ontology.timeseries.summary import HistorySummaryRequest
from backend.modules.ontology.timeseries.summary_index import build_summary_index
from backend.modules.ontology.timeseries.summary_result_cache import (
    CachedCohortIndex,
    SummaryCacheContext,
)
from backend.modules.permissions import add_member
from backend.tests.api.ontology.test_ontology_entity_query import _seed_players
from backend.tests.support.guest_access import (
    define_dimension,
    grant_principal,
    restrict_entity,
)
from backend.tests.support.protected_values import protect_property

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def _read(client, project, ids, **kwargs):
    return client.post(
        "/api/ontology/entities/timeseries-snapshot/batch",
        params={"project_id": str(project.id)},
        json={
            "entity_ids": [str(id) for id in ids],
            "as_of": "2026-06-01T00:00:00Z",
            "property_names": ["role"],
            "include_history": True,
            **kwargs,
        },
    )


@pytest.mark.parametrize(
    ("view", "fields", "expected_properties"),
    [("full", ["position"], {"position": "G"}), ("summary", [], None)],
)
def test_summary_cohort_uses_the_same_visibility_and_property_boundary(
    admin_client, db_session, project, monkeypatch, view, fields, expected_properties
):
    person = _seed_players(db_session, project)["Ada"]
    source = CohortSource(uuid.uuid4(), person.id, person.id)
    visibility_dimensions: list[str] = []
    property_dimensions: list[str] = []
    original_entity_visibility = entity_cohort.entity_visibility
    original_property_visibility = entity_cohort.visible_timeseries_property_names

    def record_entity_visibility(*args, **kwargs):
        visibility_dimensions.append(kwargs["operation"])
        return original_entity_visibility(*args, **kwargs)

    def record_property_visibility(*args, **kwargs):
        property_dimensions.append(kwargs["operation"])
        return original_property_visibility(*args, **kwargs)

    monkeypatch.setattr(entity_cohort, "entity_visibility", record_entity_visibility)
    monkeypatch.setattr(
        EntityVisibility,
        "page",
        lambda *a, **k: pytest.fail("cohort admission must not sort the directory"),
    )
    monkeypatch.setattr(
        entity_cohort, "visible_timeseries_property_names", record_property_visibility
    )
    monkeypatch.setattr(entity_cohort, "MAX_SUMMARY_CELLS", 1)

    def reject_full_entity_load(*args, **kwargs):
        raise AssertionError("projected cohorts must not load complete entity documents")

    monkeypatch.setattr(entity_hydration, "entities_by_id", reject_full_entity_load)
    monkeypatch.setattr(entity_hydration, "load_avatar_map", reject_full_entity_load)
    if view == "summary":
        monkeypatch.setattr(entity_hydration, "entity_summaries_by_id", reject_full_entity_load)
        monkeypatch.setattr(entity_hydration, "entity_fields", reject_full_entity_load)
    monkeypatch.setattr(
        entity_cohort_sources, "discover_cached_cohort_sources", lambda *a, **k: [source]
    )
    packed_writes = []
    monkeypatch.setattr(
        entity_cohort,
        "write_cached_cohort_summaries",
        lambda context, summaries, **kwargs: packed_writes.append((context, summaries, kwargs)),
    )
    monkeypatch.setattr(
        entity_cohort,
        "write_cached_summaries",
        lambda *args, **kwargs: pytest.fail("a complete cohort must use the packed cache"),
    )
    monkeypatch.setattr(
        entity_cohort,
        "summarize_cached_cohort",
        lambda *a, **k: {
            person.id: [
                {
                    "group": {},
                    "observation_count": 2,
                    "timestamps": [],
                    "values": {
                        "points": {
                            "count": 2,
                            "numeric_count": 2,
                            "sum": 30,
                            "mean": 15,
                            "min": 10,
                            "max": 20,
                            "first": 10,
                            "last": 20,
                            "source_ref_ids": [],
                        }
                    },
                }
            ]
        },
    )

    response = admin_client.post(
        "/api/ontology/entities/timeseries-snapshot/batch",
        params={"project_id": str(project.id)},
        json={
            "entity_ids": [],
            "cohort": {"entity_type": "player", "fields": fields, "view": view},
            "as_of": "2025-12-31T00:00:00Z",
            "include_snapshot": False,
            "property_names": ["points"],
            "history_summary": {
                "start": "2025-01-01T00:00:00Z",
                "end": "2025-12-31T00:00:00Z",
                "anchor_property": "points",
                "timestamp_mode": "none",
                "include_source_refs": False,
                "value_fields": ["numeric_count", "sum", "last"],
            },
        },
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["summaries_complete"] is True
    assert body["has_more"] is False
    assert body["next_cursor"] is None
    assert body["requested_limit"] == 1000
    assert body["effective_limit"] == 1
    expected_entity = {
        "id": str(person.id),
        "entity_type": "player",
        "canonical_name": "Ada",
        "mention_count": 1,
        "avatar_url": None,
    }
    if expected_properties is not None:
        expected_entity["properties"] = expected_properties
    returned_entity = body["items"][0]["entity"]
    assert returned_entity.pop("created_at") and returned_entity.pop("updated_at")
    assert body["items"] == [
        {
            "entity_id": str(person.id),
            "entity": expected_entity,
            "values": [],
            "summaries": [
                {
                    "group": {},
                    "observation_count": 2,
                    "timestamps": [],
                    "values": {
                        "points": {
                            "numeric_count": 2,
                            "sum": 30,
                            "last": 20,
                        }
                    },
                }
            ],
        }
    ]
    assert packed_writes[0][1][person.id][0]["values"]["points"]["sum"] == 30
    assert packed_writes[0][2]["value_fields"] == ["numeric_count", "sum", "last"]
    assert packed_writes[0][2]["request"].anchor_property == "points"
    assert packed_writes[0][2]["request"].projection is None
    assert visibility_dimensions == ["aggregate"]
    assert property_dimensions == ["aggregate"]


def _viewer(db_session, project, normal_user) -> None:
    add_member(
        db_session,
        project_id=project.id,
        user_id=normal_user.id,
        role="viewer",
        added_by=project.owner_id,
    )


def _restrict(db_session, project, person, restriction_kind):
    """A record restriction, or a protected ``points`` value, the viewer lacks."""

    defined = define_dimension(db_session, project, "scouting", ["staff"])
    if restriction_kind == "record":
        restrict_entity(db_session, defined, person.id, "staff")
    else:
        protect_property(db_session, defined, person.id, "points", "staff")
    db_session.commit()
    return defined


@pytest.mark.parametrize("restriction_kind", ["record", "property"])
def test_summary_cohort_never_discloses_restricted_history(
    user_client,
    db_session,
    project,
    normal_user,
    monkeypatch,
    restriction_kind,
):
    person = _seed_players(db_session, project)["Ada"]
    person.properties = {**person.properties, "points": 1}
    db_session.add(person)
    db_session.commit()
    _viewer(db_session, project, normal_user)
    person_id = person.id
    defined = _restrict(db_session, project, person, restriction_kind)
    source = CohortSource(uuid.uuid4(), person_id, person_id)
    monkeypatch.setattr(
        entity_cohort_sources, "discover_cached_cohort_sources", lambda *a, **k: [source]
    )
    # This test supplies a synthetic source and exercises owner-level filtering.
    monkeypatch.setattr(entity_cohort_sources, "summary_inputs_are_open", lambda *a: True)

    cached = {
        person_id: [
            {
                "group": {},
                "observation_count": 1,
                "timestamps": [],
                "values": {"points": {"count": 1, "numeric_count": 1, "sum": 1}},
            }
        ]
    }
    monkeypatch.setattr(entity_cohort, "read_cached_cohort_summaries", lambda *a, **k: cached)
    monkeypatch.setattr(
        entity_cohort,
        "summarize_cached_cohort",
        lambda *a, **k: pytest.fail("a packed hit must not recompute summaries"),
    )
    request = {
        "entity_ids": [],
        "cohort": {"entity_type": "player", "view": "summary"},
        "as_of": "2025-12-31T00:00:00Z",
        "include_snapshot": False,
        "property_names": ["points"],
        "history_summary": {
            "start": "2025-01-01T00:00:00Z",
            "end": "2025-12-31T00:00:00Z",
            "anchor_property": "points",
            "timestamp_mode": "none",
            "include_source_refs": False,
        },
    }

    response = user_client.post(
        "/api/ontology/entities/timeseries-snapshot/batch",
        params={"project_id": str(project.id)},
        json=request,
    )

    assert response.status_code == 200, response.text
    assert response.json()["items"] == []

    grant_principal(db_session, defined, AccessPrincipal("user", str(normal_user.id)), "staff")
    db_session.commit()
    cleared = user_client.post(
        "/api/ontology/entities/timeseries-snapshot/batch",
        params={"project_id": str(project.id)},
        json=request,
    )
    assert cleared.status_code == 200, cleared.text
    assert [item["entity_id"] for item in cleared.json()["items"]] == [str(person_id)]


def test_summary_projection_applies_current_property_restrictions(
    user_client,
    db_session,
    project,
    normal_user,
    monkeypatch,
):
    person = _seed_players(db_session, project)["Ada"]
    add_member(
        db_session,
        project_id=project.id,
        user_id=normal_user.id,
        role="viewer",
        added_by=project.owner_id,
    )
    person.properties = {**person.properties, "points": 7}
    db_session.add(person)
    db_session.commit()
    _restrict(db_session, project, person, "property")
    summary_request = HistorySummaryRequest(
        start=datetime(2025, 1, 1, tzinfo=UTC),
        end=datetime(2025, 12, 31, tzinfo=UTC),
        anchor_property="points",
        projection={"measures": ["entity_count", "observation_count"]},
    )
    summaries = {
        person.id: [
            {
                "group": {},
                "observation_count": 7,
                "timestamps": [],
                "values": {"points": {"count": 7}},
            }
        ]
    }
    current_serving_states: list[bool] = []
    monkeypatch.setattr(
        entity_cohort,
        "register_summary_shape",
        lambda *a, **k: current_serving_states.append(k["current_serving_state"]),
    )
    monkeypatch.setattr(
        entity_cohort,
        "read_cached_cohort_projection",
        lambda *a, **k: pytest.fail("a cached index must not decode the full projection"),
    )
    monkeypatch.setattr(
        entity_cohort_sources,
        "discover_cached_cohort_sources",
        lambda *a, **k: pytest.fail("a materialized projection must not rescan source history"),
    )
    monkeypatch.setattr(
        entity_cohort,
        "read_cached_cohort_index",
        lambda *a, **k: CachedCohortIndex(
            build_summary_index(summaries, summary_request), "old-revision", False
        ),
    )
    projection_reads: list[bool] = []
    original_projection_rows = EntityVisibility.projection_rows

    def record_projection_read(visibility):
        projection_reads.append(visibility.operation == "aggregate")
        return original_projection_rows(visibility)

    monkeypatch.setattr(EntityVisibility, "projection_rows", record_projection_read)

    response = user_client.post(
        "/api/ontology/entities/timeseries-snapshot/batch",
        params={"project_id": str(project.id)},
        json={
            "entity_ids": [],
            "cohort": {"entity_type": "player", "view": "summary"},
            "as_of": "2025-12-31T00:00:00Z",
            "include_snapshot": False,
            "property_names": ["points"],
            "history_summary": {
                "start": "2025-01-01T00:00:00Z",
                "end": "2025-12-31T00:00:00Z",
                "anchor_property": "points",
                "timestamp_mode": "none",
                "include_source_refs": False,
                "projection": {"measures": ["entity_count", "observation_count"]},
            },
        },
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["summary_projection"] == {
        "status": "stale",
        "fresh": False,
        "revision": "old-revision",
    }
    assert current_serving_states == [False]
    assert body["summary_index"]["measures"] == {
        "entity_count": 0,
        "observation_count": 0,
    }
    assert projection_reads == [True]


@pytest.mark.parametrize(
    ("cache_context", "expected_detail"),
    [
        (
            None,
            {
                "code": "summary_projection_unavailable",
                "message": "Summary projection is unavailable.",
            },
        ),
        (
            SummaryCacheContext("current-prefix", stable_prefix="shape-prefix", revision="rev"),
            {
                "code": "summary_projection_warming",
                "message": "Summary projection is warming.",
                "retry_after_seconds": 5,
            },
        ),
    ],
)
def test_summary_projection_cold_miss_returns_explicit_state_without_source_discovery(
    admin_client,
    project,
    monkeypatch,
    cache_context,
    expected_detail,
):
    # No wait budget: this test is about the answer a build that outlasts the
    # budget gets, not about waiting.
    monkeypatch.setattr(settings, "ontology_summary_cold_wait_seconds", 0)
    monkeypatch.setattr(entity_cohort, "summary_cache_context", lambda *a, **k: cache_context)
    monkeypatch.setattr(entity_cohort, "register_summary_shape", lambda *a, **k: None)
    monkeypatch.setattr(entity_cohort, "read_cached_cohort_projection", lambda *a, **k: None)
    monkeypatch.setattr(entity_cohort, "read_cached_cohort_index", lambda *a, **k: None)
    monkeypatch.setattr(entity_cohort, "empty_visible_projection", lambda **_kwargs: None)
    monkeypatch.setattr(
        entity_cohort_sources,
        "discover_cached_cohort_sources",
        lambda *a, **k: pytest.fail("a cold projection must not discover cohort sources"),
    )

    response = admin_client.post(
        "/api/ontology/entities/timeseries-snapshot/batch",
        params={"project_id": str(project.id)},
        json={
            "entity_ids": [],
            "cohort": {"entity_type": "player", "view": "summary"},
            "as_of": "2025-12-31T00:00:00Z",
            "include_snapshot": False,
            "property_names": ["points"],
            "history_summary": {
                "start": "2025-01-01T00:00:00Z",
                "end": "2025-12-31T00:00:00Z",
                "anchor_property": "points",
                "timestamp_mode": "none",
                "include_source_refs": False,
                "projection": {"measures": ["entity_count"]},
            },
        },
    )

    assert response.status_code == 503, response.text
    assert response.json() == {"detail": expected_detail}
    assert response.headers.get("Retry-After") == (
        "5" if expected_detail["code"] == "summary_projection_warming" else None
    )


def _cold_projection_request():
    return {
        "entity_ids": [],
        "cohort": {"entity_type": "player", "view": "summary"},
        "as_of": "2025-12-31T00:00:00Z",
        "include_snapshot": False,
        "property_names": ["points"],
        "history_summary": {
            "start": "2025-01-01T00:00:00Z",
            "end": "2025-12-31T00:00:00Z",
            "anchor_property": "points",
            "timestamp_mode": "none",
            "include_source_refs": False,
            "projection": {"measures": ["entity_count"]},
        },
    }


def test_first_read_of_a_shape_is_answered_from_the_build_it_triggered(
    admin_client, project, monkeypatch
):
    """Generated clients and raw HTTP do not retry, so the server waits for the first build."""
    context = SummaryCacheContext("current-prefix", stable_prefix="shape-prefix", revision="rev")
    summary_request = HistorySummaryRequest(
        start=datetime(2025, 1, 1, tzinfo=UTC),
        end=datetime(2025, 12, 31, tzinfo=UTC),
        anchor_property="points",
        projection={"measures": ["entity_count"]},
    )
    built = CachedCohortIndex(build_summary_index({}, summary_request), "rev", True)
    reads: list[int] = []
    current_serving_states: list[bool] = []

    def index_after_worker_build(*_args, **_kwargs):
        reads.append(1)
        return built if len(reads) > 1 else None

    monkeypatch.setattr(settings, "ontology_summary_cold_wait_seconds", 5)
    monkeypatch.setattr(summary_projection_wait, "has_servable_projection", lambda _ctx: True)
    monkeypatch.setattr(entity_cohort, "summary_cache_context", lambda *a, **k: context)
    monkeypatch.setattr(
        entity_cohort,
        "register_summary_shape",
        lambda *a, **k: current_serving_states.append(k["current_serving_state"]),
    )
    monkeypatch.setattr(entity_cohort, "read_cached_cohort_projection", lambda *a, **k: None)
    monkeypatch.setattr(entity_cohort, "read_cached_cohort_index", index_after_worker_build)
    monkeypatch.setattr(
        entity_cohort_sources,
        "discover_cached_cohort_sources",
        lambda *a, **k: pytest.fail("a cold projection must not discover cohort sources"),
    )

    response = admin_client.post(
        "/api/ontology/entities/timeseries-snapshot/batch",
        params={"project_id": str(project.id)},
        json=_cold_projection_request(),
    )

    assert response.status_code == 200, response.text
    assert response.json()["summary_projection"]["status"] == "current"
    assert len(reads) == 2
    assert current_serving_states == [False, True]


def test_a_build_that_outlasts_the_wait_is_one_retryable_503_not_two_attempts(
    admin_client, project, monkeypatch
):
    context = SummaryCacheContext("current-prefix", stable_prefix="shape-prefix", revision="rev")
    attempts: list[int] = []
    monkeypatch.setattr(settings, "ontology_summary_cold_wait_seconds", 1)
    monkeypatch.setattr(summary_projection_wait, "has_servable_projection", lambda _ctx: False)
    monkeypatch.setattr(summary_projection_wait, "_POLL_SECONDS", 0.05)
    monkeypatch.setattr(entity_cohort, "summary_cache_context", lambda *a, **k: context)
    monkeypatch.setattr(entity_cohort, "register_summary_shape", lambda *a, **k: attempts.append(1))
    monkeypatch.setattr(entity_cohort, "read_cached_cohort_projection", lambda *a, **k: None)
    monkeypatch.setattr(entity_cohort, "read_cached_cohort_index", lambda *a, **k: None)

    response = admin_client.post(
        "/api/ontology/entities/timeseries-snapshot/batch",
        params={"project_id": str(project.id)},
        json=_cold_projection_request(),
    )

    assert response.status_code == 503, response.text
    assert response.json()["detail"]["code"] == "summary_projection_warming"
    assert response.headers["Retry-After"] == "5"
    assert len(attempts) == 1


def _warm_cohort_request(cursor=None):
    return {
        "entity_ids": [],
        "cohort": {"entity_type": "player", "view": "summary", "cursor": cursor},
        "as_of": "2025-12-31T00:00:00Z",
        "include_snapshot": False,
        "property_names": ["points"],
        "history_summary": {
            "start": "2025-01-01T00:00:00Z",
            "end": "2025-12-31T00:00:00Z",
            "anchor_property": "points",
            "timestamp_mode": "none",
            "include_source_refs": False,
            "value_fields": ["numeric_count", "sum"],
        },
    }


def _points(value):
    return [
        {
            "group": {},
            "observation_count": 1,
            "timestamps": [],
            "values": {"points": {"count": 1, "numeric_count": 1, "sum": value}},
        }
    ]


def test_paged_projection_loads_only_visible_owners_without_decoding_the_full_snapshot(
    user_client, db_session, project, normal_user, monkeypatch
):
    from backend.modules.ontology.timeseries.summary_page_cache import CohortPages

    players = _seed_players(db_session, project)
    ids = {name: player.id for name, player in players.items()}
    add_member(
        db_session,
        project_id=project.id,
        user_id=normal_user.id,
        role="viewer",
        added_by=project.owner_id,
    )
    defined = define_dimension(db_session, project, "scouting", ["staff"])
    restrict_entity(db_session, defined, ids["Eve"], "staff")
    db_session.commit()
    summaries = {player_id: _points(index) for index, player_id in enumerate(ids.values())}
    pages = CohortPages(sorted(summaries, key=str), [], "unused")
    context = SummaryCacheContext("test-prefix", "test-shape", "rev-1", open_inputs=True)
    monkeypatch.setattr(entity_cohort, "summary_cache_context", lambda *a, **k: context)
    monkeypatch.setattr(entity_cohort, "read_manifest", lambda _context: pages)
    current_serving_states: list[bool] = []
    monkeypatch.setattr(
        entity_cohort,
        "register_summary_shape",
        lambda *a, **k: current_serving_states.append(k["current_serving_state"]),
    )
    monkeypatch.setattr(entity_cohort, "MAX_SUMMARY_CELLS", 2)
    monkeypatch.setattr(
        entity_cohort,
        "read_cached_cohort_projection",
        lambda *a, **k: pytest.fail("a complete page must not decode the full snapshot"),
    )
    requested: list[uuid.UUID] = []

    def read_selected(_pages, page_ids):
        requested.extend(page_ids)
        return {owner: summaries[owner] for owner in page_ids}

    monkeypatch.setattr(entity_cohort_page, "read_pages", read_selected)
    returned = []
    cursor = None
    while True:
        response = user_client.post(
            "/api/ontology/entities/timeseries-snapshot/batch",
            params={"project_id": str(project.id)},
            json=_warm_cohort_request(cursor),
        )
        assert response.status_code == 200, response.text
        body = response.json()
        returned.extend(item["entity_id"] for item in body["items"])
        if not body["has_more"]:
            break
        cursor = body["next_cursor"]
        assert len(returned) <= len(ids)
    assert sorted(returned) == sorted(str(value) for name, value in ids.items() if name != "Eve")
    assert ids["Eve"] not in requested
    assert len(requested) == len(set(requested)) == len(returned)
    assert current_serving_states and all(current_serving_states)


@pytest.mark.parametrize(
    ("fresh", "page_size", "hidden_names"),
    [(True, 2, ("Eve",)), (False, 2, ("Eve",)), (True, 1, ("Ada", "Bea", "Cal"))],
)
def test_a_multi_page_cohort_pages_through_a_fresh_projection_under_current_access(
    user_client, db_session, project, normal_user, monkeypatch, fresh, page_size, hidden_names
):
    """A cohort that spans two pages: each page rebuilt it from the raw cache
    because a fresh projection only served single-page cohorts."""

    from backend.modules.ontology.timeseries.summary_result_cache import (
        CachedCohortProjection,
    )

    players = _seed_players(db_session, project)
    player_ids = {name: player.id for name, player in players.items()}
    add_member(
        db_session,
        project_id=project.id,
        user_id=normal_user.id,
        role="viewer",
        added_by=project.owner_id,
    )
    defined = define_dimension(db_session, project, "scouting", ["staff"])
    for name in hidden_names:
        restrict_entity(db_session, defined, player_ids[name], "staff")
    db_session.commit()
    summaries = {player_id: _points(index) for index, player_id in enumerate(player_ids.values())}
    monkeypatch.setattr(entity_cohort, "MAX_SUMMARY_CELLS", page_size)
    monkeypatch.setattr(
        entity_cohort,
        "read_cached_cohort_projection",
        lambda *a, **k: CachedCohortProjection(summaries, "rev-1", fresh),
    )
    hydrated_sizes: list[int] = []
    original_hydrate = entity_cohort_page.hydrate_entity_rows

    def record_hydration(*args, **kwargs):
        hydrated_sizes.append(len(kwargs["entity_ids"]))
        return original_hydrate(*args, **kwargs)

    monkeypatch.setattr(entity_cohort_page, "hydrate_entity_rows", record_hydration)
    if fresh:
        for name in ("discover_cached_cohort_sources", "summarize_cached_cohort"):
            monkeypatch.setattr(
                entity_cohort_sources
                if name == "discover_cached_cohort_sources"
                else entity_cohort,
                name,
                lambda *a, **k: pytest.fail("a fresh projection serves every page"),
            )
    else:
        # The synthetic sources in this test stand in for already admitted inputs.
        monkeypatch.setattr(entity_cohort_sources, "summary_inputs_are_open", lambda *a: True)
        sources = [
            CohortSource(uuid.uuid4(), player_id, player_id) for player_id in player_ids.values()
        ]
        monkeypatch.setattr(
            entity_cohort_sources, "discover_cached_cohort_sources", lambda *a, **k: sources
        )
        monkeypatch.setattr(
            entity_cohort,
            "summarize_cached_cohort",
            lambda *a, **k: {player_id: _points(1) for player_id in player_ids.values()},
        )

    pages = []
    cursor = None
    while True:
        response = user_client.post(
            "/api/ontology/entities/timeseries-snapshot/batch",
            params={"project_id": str(project.id)},
            json=_warm_cohort_request(cursor),
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["effective_limit"] == page_size
        pages.append(body)
        if not body["has_more"]:
            break
        cursor = body["next_cursor"]
        assert len(pages) < 5

    returned = [item["entity_id"] for page in pages for item in page["items"]]
    visible = sorted(
        str(player_id) for name, player_id in player_ids.items() if name not in hidden_names
    )
    assert sorted(returned) == visible
    assert len(returned) == len(set(returned))
    assert all(len(page["items"]) == page_size for page in pages[:-1])
    assert len(pages) == -(-len(visible) // page_size)
    if fresh:
        assert pages[0]["summary_projection"]["status"] == "current"
    # A page governs and hydrates only owners it can return, growing its
    # window only while hidden owners keep the page short.
    assert max(hydrated_sizes) <= 2 * (page_size + 1)
