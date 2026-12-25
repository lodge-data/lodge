"""The cohort read serves a narrow shape from a broader one without weakening authorization."""

from __future__ import annotations

import uuid

import pytest

from backend.api.ontology import entity_cohort, entity_cohort_sources
from backend.core.middleware.principal_context import AccessPrincipal
from backend.modules.ontology.timeseries.cohort import CohortSource
from backend.modules.ontology.timeseries.summary_result_cache import (
    CachedCohortProjection,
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

CONTEXT = SummaryCacheContext("current-prefix", stable_prefix="shape-prefix", revision="rev-2")


def _request(*, projection: bool = False):
    return {
        "entity_ids": [],
        "cohort": {
            "entity_type": "player",
            "view": "summary",
            "group_filters": {"team": ["7"], "season": ["2025-26"]},
        },
        "as_of": "2025-12-31T00:00:00Z",
        "include_snapshot": False,
        "property_names": ["points", "team", "season"],
        "history_summary": {
            "start": "2025-01-01T00:00:00Z",
            "end": "2025-12-31T00:00:00Z",
            "anchor_property": "points",
            "group_by": ["team", "season"],
            "timestamp_mode": "none",
            "include_source_refs": False,
            "value_fields": ["numeric_count", "sum"],
            **({"projection": {"measures": ["entity_count"]}} if projection else {}),
        },
    }


def _points(value):
    return [
        {
            "group": {"team": "7", "season": "2025-26"},
            "observation_count": 1,
            "timestamps": [],
            "values": {"points": {"numeric_count": 1, "sum": value}},
        }
    ]


@pytest.fixture
def served(monkeypatch):
    """Record what the read does; a test sets what the superset lookup returns."""
    calls = {"register": 0, "lookup": [], "projection": None}

    def lookup(session, *, base, read):
        calls["lookup"].append((base, read))
        return calls["projection"]

    monkeypatch.setattr(entity_cohort, "summary_cache_context", lambda *a, **k: CONTEXT)
    monkeypatch.setattr(
        entity_cohort,
        "register_summary_shape",
        lambda *a, **k: calls.__setitem__("register", calls["register"] + 1),
    )
    monkeypatch.setattr(entity_cohort, "read_cached_cohort_projection", lambda *a, **k: None)
    monkeypatch.setattr(entity_cohort, "read_superset_projection", lookup)
    return calls


def _forbid_source_reads(monkeypatch):
    for name in ("discover_cached_cohort_sources", "summarize_cached_cohort"):
        monkeypatch.setattr(
            entity_cohort_sources if name == "discover_cached_cohort_sources" else entity_cohort,
            name,
            lambda *a, **k: pytest.fail("a read served from a broader shape reads no sources"),
        )


@pytest.mark.parametrize("fresh", [True, False])
def test_a_read_served_from_a_broader_shape_builds_and_registers_nothing(
    admin_client, db_session, project, monkeypatch, served, fresh
) -> None:
    players = _seed_players(db_session, project)
    served["projection"] = CachedCohortProjection(
        {player.id: _points(index) for index, player in enumerate(players.values())},
        "rev-2" if fresh else "rev-1",
        fresh,
    )
    _forbid_source_reads(monkeypatch)

    response = admin_client.post(
        "/api/ontology/entities/timeseries-snapshot/batch",
        params={"project_id": str(project.id)},
        json=_request(),
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert sorted(item["entity_id"] for item in body["items"]) == sorted(
        str(player.id) for player in players.values()
    )
    assert body["summary_projection"] == {
        "status": "current" if fresh else "stale",
        "fresh": fresh,
        "revision": "rev-2" if fresh else "rev-1",
    }
    assert served["register"] == 0
    base, read = served["lookup"][0]
    assert base is CONTEXT
    assert read.group_filters == {"team": ["7"], "season": ["2025-26"]}
    assert read.property_names == {"points", "team", "season"}


def test_current_record_and_property_restrictions_still_apply_to_a_served_read(
    user_client, db_session, project, normal_user, monkeypatch, served
) -> None:
    players = _seed_players(db_session, project)
    player_ids = {name: player.id for name, player in players.items()}
    add_member(
        db_session,
        project_id=project.id,
        user_id=normal_user.id,
        role="viewer",
        added_by=project.owner_id,
    )
    players["Ada"].properties = {**players["Ada"].properties, "points": 30}
    db_session.add(players["Ada"])
    db_session.commit()
    defined = define_dimension(db_session, project, "scouting", ["staff"])
    restrict_entity(db_session, defined, player_ids["Eve"], "staff")
    protect_property(db_session, defined, player_ids["Ada"], "points", "staff")
    db_session.commit()
    served["projection"] = CachedCohortProjection(
        {player_ids[name]: _points(index) for index, name in enumerate(players)},
        "rev-2",
        True,
    )
    _forbid_source_reads(monkeypatch)

    response = user_client.post(
        "/api/ontology/entities/timeseries-snapshot/batch",
        params={"project_id": str(project.id)},
        json=_request(),
    )

    assert response.status_code == 200, response.text
    returned = {item["entity_id"] for item in response.json()["items"]}
    hidden = {str(player_ids["Eve"]), str(player_ids["Ada"])}
    assert returned == {str(player_id) for player_id in player_ids.values()} - hidden

    grant_principal(db_session, defined, AccessPrincipal("user", str(normal_user.id)), "staff")
    db_session.commit()
    cleared = user_client.post(
        "/api/ontology/entities/timeseries-snapshot/batch",
        params={"project_id": str(project.id)},
        json=_request(),
    )
    assert cleared.status_code == 200, cleared.text
    assert {item["entity_id"] for item in cleared.json()["items"]} == {
        str(player_id) for player_id in player_ids.values()
    }


def test_a_read_no_broader_shape_can_serve_registers_and_builds_as_before(
    admin_client, db_session, project, monkeypatch, served
) -> None:
    players = _seed_players(db_session, project)
    sources = [CohortSource(uuid.uuid4(), p.id, p.id) for p in players.values()]
    monkeypatch.setattr(
        entity_cohort_sources, "discover_cached_cohort_sources", lambda *a, **k: sources
    )
    monkeypatch.setattr(
        entity_cohort,
        "summarize_cached_cohort",
        lambda *a, **k: {p.id: _points(1) for p in players.values()},
    )

    response = admin_client.post(
        "/api/ontology/entities/timeseries-snapshot/batch",
        params={"project_id": str(project.id)},
        json=_request(),
    )

    assert response.status_code == 200, response.text
    assert len(response.json()["items"]) == len(players)
    assert served["register"] == 1
    assert len(served["lookup"]) == 1


def test_a_shape_with_its_own_current_projection_never_looks_for_a_broader_one(
    admin_client, db_session, project, monkeypatch, served
) -> None:
    players = _seed_players(db_session, project)
    own = CachedCohortProjection({p.id: _points(1) for p in players.values()}, "rev-2", True)
    monkeypatch.setattr(entity_cohort, "read_cached_cohort_projection", lambda *a, **k: own)
    _forbid_source_reads(monkeypatch)

    response = admin_client.post(
        "/api/ontology/entities/timeseries-snapshot/batch",
        params={"project_id": str(project.id)},
        json=_request(),
    )

    assert response.status_code == 200, response.text
    assert served["lookup"] == []
    assert served["register"] == 1


def test_an_aggregate_projection_read_is_not_served_from_another_shape(
    admin_client, project, monkeypatch, served
) -> None:
    from backend.modules.ontology.timeseries.summary_result_cache import CachedCohortIndex

    monkeypatch.setattr(
        entity_cohort,
        "read_cached_cohort_index",
        lambda *a, **k: CachedCohortIndex({"owners": {}}, "rev-2", True),
    )

    response = admin_client.post(
        "/api/ontology/entities/timeseries-snapshot/batch",
        params={"project_id": str(project.id)},
        json=_request(projection=True),
    )

    assert response.status_code == 200, response.text
    assert served["lookup"] == []


def test_a_current_broader_shape_replaces_an_own_projection_that_is_behind(
    admin_client, db_session, project, monkeypatch, served
) -> None:
    players = _seed_players(db_session, project)
    behind = CachedCohortProjection({p.id: _points(1) for p in players.values()}, "rev-1", False)
    monkeypatch.setattr(entity_cohort, "read_cached_cohort_projection", lambda *a, **k: behind)
    served["projection"] = CachedCohortProjection(
        {p.id: _points(2) for p in players.values()}, "rev-2", True
    )
    _forbid_source_reads(monkeypatch)

    response = admin_client.post(
        "/api/ontology/entities/timeseries-snapshot/batch",
        params={"project_id": str(project.id)},
        json=_request(),
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["summary_projection"]["revision"] == "rev-2"
    assert served["register"] == 0


def test_a_broader_shape_that_is_also_behind_does_not_replace_an_own_projection_that_is_behind(
    admin_client, db_session, project, monkeypatch, served
) -> None:
    players = _seed_players(db_session, project)
    behind = CachedCohortProjection({p.id: _points(1) for p in players.values()}, "rev-1", False)
    monkeypatch.setattr(entity_cohort, "read_cached_cohort_projection", lambda *a, **k: behind)
    served["projection"] = CachedCohortProjection(
        {p.id: _points(2) for p in players.values()}, "rev-0", False
    )
    sources = [CohortSource(uuid.uuid4(), p.id, p.id) for p in players.values()]
    monkeypatch.setattr(
        entity_cohort_sources, "discover_cached_cohort_sources", lambda *a, **k: sources
    )
    monkeypatch.setattr(
        entity_cohort,
        "summarize_cached_cohort",
        lambda *a, **k: {p.id: _points(3) for p in players.values()},
    )

    response = admin_client.post(
        "/api/ontology/entities/timeseries-snapshot/batch",
        params={"project_id": str(project.id)},
        json=_request(),
    )

    assert response.status_code == 200, response.text
    assert len(response.json()["items"]) == len(players)
    assert served["register"] == 1


def test_current_open_input_cohort_uses_a_proved_superset(
    admin_client, db_session, project, monkeypatch, served
) -> None:
    from dataclasses import replace

    players = _seed_players(db_session, project)
    open_context = replace(CONTEXT, open_inputs=True)
    monkeypatch.setattr(entity_cohort, "summary_cache_context", lambda *a, **k: open_context)
    served["projection"] = CachedCohortProjection(
        {player.id: _points(index) for index, player in enumerate(players.values())},
        "rev-2",
        True,
    )
    _forbid_source_reads(monkeypatch)
    response = admin_client.post(
        "/api/ontology/entities/timeseries-snapshot/batch",
        params={"project_id": str(project.id)},
        json=_request(),
    )
    assert response.status_code == 200, response.text
    assert len(response.json()["items"]) == len(players)
    assert served["lookup"][0][0] is open_context
