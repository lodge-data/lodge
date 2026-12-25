"""Full histories share the snapshot route's authorization and redaction boundary."""

import uuid
from datetime import UTC, datetime

import pytest

from backend.api.ontology import entity_batch
from backend.core.middleware.principal_context import AccessPrincipal
from backend.modules.ontology.timeseries import (
    cache_window_read,
    history_batch,
    read_inputs,
    snapshot,
)
from backend.modules.ontology.timeseries.observations import insert_entity_timeseries_observation
from backend.modules.permissions import add_member
from backend.tests.api.ontology.test_ontology_entity_query import _seed_players
from backend.tests.support.guest_access import (
    define_dimension,
    grant_principal,
    restrict_operation,
)
from backend.tests.support.protected_values import protect_property

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]

SUMMARY = {
    "include_history": False,
    "history_summary": {
        "start": "2020-01-01T00:00:00Z",
        "end": "2020-12-31T00:00:00Z",
        "anchor_property": "role",
        "group_by": ["role"],
    },
}


def _observe(session, entity, actor_id):
    for value, start, end in [("Coach", 2020, None), ("Athlete", 2018, 2022)]:
        insert_entity_timeseries_observation(
            session,
            entity=entity,
            property_name="role",
            observed_at=datetime(2026, 1, 1, tzinfo=UTC),
            value=value,
            value_type="string",
            valid_from=datetime(start, 1, 1, tzinfo=UTC),
            valid_to=datetime(end, 12, 31, tzinfo=UTC) if end else None,
            evidence="Published staff history",
            actor_id=actor_id,
        )
    session.commit()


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


def test_full_history_preserves_expired_and_overlapping_categories(
    admin_client, db_session, project, admin_user
):
    people = _seed_players(db_session, project)
    _observe(db_session, people["Ada"], admin_user.id)
    response = _read(admin_client, project, [p.id for p in people.values()])
    assert response.status_code == 200, response.text
    assert response.json()["histories_complete"] is True
    items = {item["entity_id"]: item for item in response.json()["items"]}
    assert len(items) == 5
    history = items[str(people["Ada"].id)]["histories"]["role"]
    assert {point["value"] for point in history} == {"Coach", "Athlete"}
    assert next(point for point in history if point["value"] == "Athlete")["valid_to"].startswith(
        "2022-"
    )
    assert items[str(people["Bea"].id)]["histories"] == {}
    invalid = _read(admin_client, project, [people["Ada"].id], property_names=[])
    assert invalid.status_code == 422


@pytest.mark.parametrize("read_options", [{}, SUMMARY])
def test_combined_read_loads_fresh_source_inputs_once_per_request(
    admin_client, db_session, project, admin_user, monkeypatch, read_options
):
    people = _seed_players(db_session, project)
    _observe(db_session, people["Ada"], admin_user.id)
    calls = {"refs": 0, "cache": 0}
    original_refs = read_inputs.list_entity_timeseries_refs
    original_cache = read_inputs.load_cached_series
    original_window_cache = cache_window_read.load_cached_series_window

    def refs(*args, **kwargs):
        calls["refs"] += 1
        return original_refs(*args, **kwargs)

    def cache(*args, **kwargs):
        calls["cache"] += 1
        return original_cache(*args, **kwargs)

    def window_cache(*args, **kwargs):
        calls["cache"] += 1
        return original_window_cache(*args, **kwargs)

    def duplicate(*args, **kwargs):
        pytest.fail("Snapshot/history must reuse the request's source inputs")

    monkeypatch.setattr(read_inputs, "list_entity_timeseries_refs", refs)
    monkeypatch.setattr(read_inputs, "load_cached_series", cache)
    monkeypatch.setattr(cache_window_read, "load_cached_series_window", window_cache)
    for module in (snapshot, history_batch):
        monkeypatch.setattr(module, "list_entity_timeseries_refs", duplicate)
        monkeypatch.setattr(module, "load_cached_series", duplicate)
    for count in (1, 2):
        response = _read(admin_client, project, [people["Ada"].id], **read_options)
        assert response.status_code == 200, response.text
        assert calls == {"refs": count, "cache": count}
        if read_options == SUMMARY:
            assert response.json()["items"][0]["summaries"][0]["observation_count"] == 1


def test_history_capacity_errors_are_explicit(
    admin_client, db_session, project, admin_user, monkeypatch
):
    people = _seed_players(db_session, project)
    _observe(db_session, people["Ada"], admin_user.id)
    monkeypatch.setattr(history_batch, "MAX_HISTORY_POINTS", 1)
    response = _read(admin_client, project, [people["Ada"].id])
    assert response.status_code == 400
    assert "request fewer" in response.json()["detail"]
    assert "items" not in response.json()


def _viewer(db_session, project, normal_user) -> None:
    add_member(
        db_session,
        project_id=project.id,
        user_id=normal_user.id,
        role="viewer",
        added_by=project.owner_id,
    )


@pytest.mark.parametrize("read_options", [{}, SUMMARY])
def test_histories_do_not_bypass_a_protected_property(
    user_client, db_session, project, normal_user, admin_user, read_options
):
    people = _seed_players(db_session, project)
    ada = people["Ada"]
    ada.properties = {**ada.properties, "role": "Coach"}
    db_session.add(ada)
    db_session.commit()
    _observe(db_session, ada, admin_user.id)
    _viewer(db_session, project, normal_user)
    defined = define_dimension(db_session, project, "staff_access", ["staff"])
    protect_property(db_session, defined, ada.id, "role", "staff")
    db_session.commit()

    response = _read(user_client, project, [ada.id], **read_options)
    assert response.status_code == 200, response.text
    assert "Coach" not in response.text
    assert "Athlete" not in response.text

    grant_principal(db_session, defined, AccessPrincipal("user", str(normal_user.id)), "staff")
    db_session.commit()
    cleared = _read(user_client, project, [ada.id], **read_options)
    assert cleared.status_code == 200, cleared.text
    assert "Coach" in cleared.text


def test_the_shared_summary_cache_is_never_consulted_for_a_restricted_reader(
    user_client, db_session, project, normal_user, monkeypatch
):
    """The shared summary cache counts every value, so only a reader cleared for
    every access tuple of the project may be answered from it."""

    person = _seed_players(db_session, project)["Ada"]
    _viewer(db_session, project, normal_user)
    defined = define_dimension(db_session, project, "staff_access", ["staff"])
    protect_property(db_session, defined, person.id, "position", "staff")
    db_session.commit()
    contexts: list[object] = []
    real_read = entity_batch.read_cached_summaries

    def record(context, entity_ids):
        contexts.append(context)
        return real_read(context, entity_ids)

    monkeypatch.setattr(entity_batch, "read_cached_summaries", record)

    response = _read(
        user_client,
        project,
        [person.id],
        include_history=False,
        include_snapshot=False,
        history_summary=SUMMARY["history_summary"],
    )

    assert response.status_code == 200, response.text
    assert contexts and all(context is None for context in contexts)


def test_explicit_summary_falls_back_only_for_direct_observation_owners(
    admin_client, db_session, project, monkeypatch
):
    people = _seed_players(db_session, project)
    ada, bea = people["Ada"], people["Bea"]
    cached = {
        bea.id: [
            {
                "group": {},
                "observation_count": 1,
                "timestamps": [],
                "values": {"points": {"count": 1, "sum": 9}},
            }
        ]
    }
    history_entities: list[uuid.UUID] = []
    monkeypatch.setattr(entity_batch, "list_direct_observation_owner_ids", lambda *a, **k: {ada.id})
    monkeypatch.setattr(entity_batch, "read_cached_summaries", lambda _context, _ids: (cached, []))
    monkeypatch.setattr(
        entity_batch,
        "load_timeseries_read_inputs",
        lambda _session, *, entities, **_kwargs: history_entities.extend(
            entity.id for entity in entities
        ),
    )
    monkeypatch.setattr(entity_batch, "read_entities_timeseries_snapshot", lambda *a, **k: [])
    monkeypatch.setattr(
        entity_batch,
        "read_snapshot_histories",
        lambda *a, **k: {
            ada.id: {
                "points": [
                    {
                        "timestamp": "2025-01-01T00:00:00+00:00",
                        "value": 4,
                    }
                ]
            }
        },
    )
    monkeypatch.setattr(
        entity_batch,
        "visible_timeseries_property_names",
        lambda _session, *, entities, **_kwargs: {
            entity.id: {"points": object()} for entity in entities
        },
    )
    monkeypatch.setattr(
        entity_batch,
        "visible_timeseries_properties",
        lambda _session, *, properties, **_kwargs: properties,
    )

    response = _read(
        admin_client,
        project,
        [ada.id, bea.id],
        include_history=False,
        include_snapshot=False,
        property_names=["points"],
        history_summary={
            "start": "2025-01-01T00:00:00Z",
            "end": "2025-12-31T00:00:00Z",
            "anchor_property": "points",
        },
    )

    assert response.status_code == 200, response.text
    assert history_entities == [ada.id]
    summaries = {item["entity_id"]: item["summaries"] for item in response.json()["items"]}
    assert summaries[str(ada.id)][0]["values"]["points"]["sum"] == 4.0
    assert summaries[str(bea.id)] == cached[bea.id]


def test_explicit_summary_caches_valid_empty_normalized_results(
    admin_client, db_session, project, monkeypatch
):
    person = _seed_players(db_session, project)["Ada"]
    entity_id = person.id
    monkeypatch.setattr(entity_batch, "read_cached_summaries", lambda _context, _ids: ({}, _ids))
    monkeypatch.setattr(entity_batch, "load_timeseries_refs", lambda *a, **k: {})
    monkeypatch.setattr(
        entity_batch,
        "summarize_cached_series",
        lambda _session, *, refs_by_owner, request: {entity_id: [] for entity_id in refs_by_owner},
    )
    writes: list[dict[uuid.UUID, list[dict[str, object]]]] = []
    monkeypatch.setattr(
        entity_batch,
        "write_cached_summaries",
        lambda _context, summaries, **_kwargs: writes.append(summaries),
    )
    monkeypatch.setattr(
        entity_batch,
        "list_direct_observation_owner_ids",
        lambda *a, **k: set(),
    )
    monkeypatch.setattr(
        entity_batch,
        "load_timeseries_read_inputs",
        lambda *a, **k: pytest.fail("empty normalized summaries must not read history"),
    )
    response = _read(
        admin_client,
        project,
        [entity_id],
        include_history=False,
        include_snapshot=False,
        property_names=["points"],
        history_summary={
            "start": "2025-01-01T00:00:00Z",
            "end": "2025-12-31T00:00:00Z",
            "anchor_property": "points",
        },
    )

    assert response.status_code == 200, response.text
    assert response.json()["items"][0]["summaries"] == []
    assert writes == [{entity_id: []}]


@pytest.mark.parametrize("read_options", [{}, SUMMARY])
def test_history_does_not_include_foreign_project_entities(
    admin_client, db_session, project, admin_user, read_options
):
    import uuid

    from backend.models.projects.projects import Project

    foreign = Project(name="Separate project", owner_id=admin_user.id, tenant_id=project.tenant_id)
    db_session.add(foreign)
    db_session.commit()
    people = _seed_players(db_session, foreign)
    _observe(db_session, people["Ada"], admin_user.id)
    response = _read(admin_client, project, [people["Ada"].id, uuid.uuid4()], **read_options)
    assert response.status_code == 200, response.text
    assert response.json()["items"] == []
    assert "Coach" not in response.text


@pytest.mark.parametrize("property_name", [None, "role"])
def test_summary_requires_the_aggregate_operation_for_records_and_properties(
    user_client,
    db_session,
    project,
    normal_user,
    admin_user,
    property_name,
):
    person = _seed_players(db_session, project)["Ada"]
    _observe(db_session, person, admin_user.id)
    person.properties = {**person.properties, "role": "Coach"}
    db_session.add(person)
    db_session.commit()
    _viewer(db_session, project, normal_user)
    defined = define_dimension(db_session, project, "analysis", ["analyst"])
    restrict_operation(
        db_session,
        defined,
        "entity",
        person.id,
        "aggregate",
        "analyst",
        property_name=property_name,
    )
    db_session.commit()

    response = _read(user_client, project, [person.id], **SUMMARY)

    assert response.status_code == 200, response.text
    items = response.json()["items"]
    assert len(items) == 1
    # The ordinary read still discloses the value; only the aggregate is refused.
    assert items[0]["values"][0]["value"] == "Coach"
    assert items[0]["summaries"] == []

    grant_principal(db_session, defined, AccessPrincipal("user", str(normal_user.id)), "analyst")
    db_session.commit()
    granted = _read(user_client, project, [person.id], **SUMMARY)
    assert granted.status_code == 200, granted.text
    assert granted.json()["items"][0]["summaries"] != []
