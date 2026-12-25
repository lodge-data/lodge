"""The transitions projection read, end to end on real SQL and the real route.

A seeded roster history is published as a time-series mapping. The per-row
method reads every player's row of each season, as an App Workspace app did, and
derives transfer events and rates in Python; the transitions read derives them
from one projection. They must be identical. The same harness proves the read is
governed like every cohort summary read, paged without loss, and served from the
read cache until the data or the summary revision changes.
"""

from __future__ import annotations

import dataclasses
import json
import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.api.ontology import entity_read_recorder
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.modules.permissions import add_member
from backend.tests.conftest import _token_for
from backend.tests.integration.misc import transitions_support as support
from backend.tests.integration.misc.transitions_fixtures import (  # noqa: F401
    SummaryWorker,
    roster_fixture,
    summary_builds_fixture,
)
from backend.tests.support.guest_access import (
    define_dimension,
    grant_principal,
    restrict_entity,
    restrict_operation,
)
from backend.tests.support.protected_values import protect_property
from backend.tests.support.read_cache import commit_boundary

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]

GENDER = "MALE"


@pytest.fixture
def disclosures(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    recorded: list[dict[str, Any]] = []

    def record(session, request, project_id, user, asset_type, asset_id, details):
        recorded.append({"asset_type": asset_type, **details})

    monkeypatch.setattr(entity_read_recorder, "record_entity_content_disclosure", record)
    return recorded


@pytest.mark.parametrize("seasons", [support.SEASONS[1:], support.SEASONS])
def test_events_and_rates_equal_the_per_row_derivation(
    admin_client: TestClient, project: Project, roster: support.Dataset, seasons: list[str]
) -> None:
    rows = [
        row
        for season in seasons
        for row in support.read_rows(admin_client, project, GENDER, season)
    ]
    expected_events, expected_rates = support.row_events_and_rates(rows, GENDER)

    result = support.read_transitions(
        admin_client, project, support.transitions_body(GENDER, seasons)
    )
    events, rates = support.transition_events_and_rates(result, GENDER)

    assert expected_events, "the seeded history must contain transfers"
    assert any(event[6] == event[8] for event in expected_events), "and a mid-season move"
    assert events == expected_events
    assert rates == expected_rates
    assert sum(pair["unsequenced"] for pair in result["pairs"]) > 0
    assert sum(pair["arrived"] for pair in result["pairs"]) > 0
    assert sum(pair["departed"] for pair in result["pairs"]) > 0


def test_membership_counts_equal_the_per_row_league_counts(
    admin_client: TestClient, project: Project, roster: support.Dataset
) -> None:
    seasons = support.SEASONS[1:]
    rows = [
        row
        for season in seasons
        for row in support.read_rows(admin_client, project, GENDER, season)
    ]

    result = support.read_transitions(
        admin_client,
        project,
        support.transitions_body(
            GENDER,
            seasons,
            rows="none",
            count_by=[{"field": "sp_team_id"}, {"field": "sp_position"}],
        ),
    )

    assert support.transition_league_counts(result) == support.row_league_counts(rows)
    assert result["rows"] == []


def test_prior_shares_equal_the_per_row_lookup(
    admin_client: TestClient, project: Project, roster: support.Dataset
) -> None:
    season = support.SEASONS[-1]
    seasons = support.SEASONS[1:]
    rows = [
        row for value in seasons for row in support.read_rows(admin_client, project, GENDER, value)
    ]

    result = support.read_transitions(
        admin_client,
        project,
        support.transitions_body(GENDER, seasons, rows="all", count_by=[], order_by="end"),
    )

    assert support.transition_prior_shares(result, season) == support.row_prior_shares(rows, season)


def test_rows_page_without_loss_and_one_build_serves_every_page(
    admin_client: TestClient, project: Project, roster: support.Dataset, summary_builds
) -> None:
    seasons = support.SEASONS
    whole = support.read_transitions(
        admin_client, project, support.transitions_body(GENDER, seasons, rows="all")
    )
    builds = len(summary_builds.builds)
    paged = support.read_transitions(
        admin_client, project, support.transitions_body(GENDER, seasons, rows="all", limit=7)
    )

    assert whole["row_count"] > 7
    assert paged["rows"] == whole["rows"]
    assert len(summary_builds.builds) == builds, "a page or a limit is not a new shape"


def test_a_bad_cursor_and_unrequested_properties_are_refused_with_the_reason(
    admin_client: TestClient, project: Project, roster: support.Dataset
) -> None:
    body = support.transitions_body(GENDER, support.SEASONS[1:])
    bad_cursor = json.loads(json.dumps(body))
    bad_cursor["history_summary"]["projection"]["transitions"]["cursor"] = "0.0.x.0"
    unrequested = json.loads(json.dumps(body))
    unrequested["property_names"] = [
        name for name in support.PROPERTIES if name != "sp_minutes_share"
    ]
    one_window = json.loads(json.dumps(body))
    one_window["history_summary"]["windows"] = one_window["history_summary"]["windows"][:1]

    for request, reason in (
        (bad_cursor, "cursor is malformed"),
        (unrequested, "sp_minutes_share"),
        (one_window, "at least two"),
    ):
        response = support.post(admin_client, project, request)
        assert response.status_code == 422, response.text
        assert reason in response.text


def test_a_caller_who_is_not_a_member_is_refused(
    client: TestClient, project: Project, roster: support.Dataset, normal_user: User
) -> None:
    headers = {"Authorization": f"Bearer {_token_for(normal_user)}"}

    response = support.post(
        client, project, support.transitions_body(GENDER, support.SEASONS[1:]), headers
    )

    assert response.status_code in {403, 404}, response.text


def test_an_aggregate_only_restriction_removes_the_entity_from_rows_and_counts(
    client: TestClient,
    db_session: Session,
    project: Project,
    roster: support.Dataset,
    normal_user: User,
) -> None:
    """Counts and transition rows are aggregates of visible, aggregate-admitted records.

    The entity itself stays readable: only the aggregate operation is refused."""
    add_member(
        db_session,
        project_id=project.id,
        user_id=normal_user.id,
        role="editor",
        added_by=project.owner_id,
    )
    headers = {"Authorization": f"Bearer {_token_for(normal_user)}"}
    body = support.transitions_body(GENDER, support.SEASONS[1:], rows="all", count_by=[])
    before = support.read_transitions(client, project, body, headers)
    restricted = uuid.UUID(sorted({row[0] for row in before["rows"] if row[2] != row[3]})[0])
    defined = define_dimension(db_session, project, "analysis", ["analyst"])
    restrict_operation(db_session, defined, "entity", restricted, "aggregate", "analyst")
    db_session.commit()
    commit_boundary(db_session)

    after = support.read_transitions(client, project, body, headers)

    assert str(restricted) in {row[0] for row in before["rows"]}
    assert str(restricted) not in {row[0] for row in after["rows"]}
    assert after["row_count"] == before["row_count"] - sum(
        1 for row in before["rows"] if row[0] == str(restricted)
    )

    def paired_total(result: dict[str, Any]) -> int:
        return sum(p["moved"] + p["stayed"] + p["unsequenced"] for p in result["pairs"])

    assert paired_total(after) == paired_total(before) - 1
    readable = client.get(f"/api/ontology/entities/{restricted}", headers=headers)
    assert readable.status_code == 200, readable.text


def test_record_and_property_restrictions_remove_entities_from_rows_and_counts(
    client: TestClient,
    db_session: Session,
    project: Project,
    roster: support.Dataset,
    normal_user: User,
) -> None:
    add_member(
        db_session,
        project_id=project.id,
        user_id=normal_user.id,
        role="viewer",
        added_by=project.owner_id,
    )
    headers = {"Authorization": f"Bearer {_token_for(normal_user)}"}
    body = support.transitions_body(GENDER, support.SEASONS[1:], rows="all", count_by=[])
    before = support.read_transitions(client, project, body, headers)
    paired = sorted({row[0] for row in before["rows"] if row[2] != row[3]})
    record_hidden, property_hidden = uuid.UUID(paired[0]), uuid.UUID(paired[1])
    defined = define_dimension(db_session, project, "scouting", ["staff"])
    restrict_entity(db_session, defined, record_hidden, "staff")
    property_entity = db_session.get(Entity, property_hidden)
    assert property_entity is not None
    property_entity.properties = {**property_entity.properties, "sp_minutes_share": 0.5}
    db_session.add(property_entity)
    db_session.commit()
    protect_property(db_session, defined, property_hidden, "sp_minutes_share", "staff")
    db_session.commit()
    commit_boundary(db_session)

    after = support.read_transitions(client, project, body, headers)

    remaining = {row[0] for row in after["rows"]}
    assert str(record_hidden) not in remaining and str(property_hidden) not in remaining
    assert len(after["rows"]) == len(before["rows"]) - sum(
        1 for row in before["rows"] if row[0] in {str(record_hidden), str(property_hidden)}
    )

    def paired_total(result: dict[str, Any]) -> int:
        return sum(p["moved"] + p["stayed"] + p["unsequenced"] for p in result["pairs"])

    assert paired_total(after) == paired_total(before) - 2
    hidden = {record_hidden, property_hidden}
    names = [f'"Player {p}"' for p, entity in roster.entity_by_player.items() if entity in hidden]
    dumped = json.dumps(after)
    assert len(names) == 2 and not any(name in dumped for name in names)

    grant_principal(db_session, defined, AccessPrincipal("user", str(normal_user.id)), "staff")
    db_session.commit()
    commit_boundary(db_session)
    cleared = support.read_transitions(client, project, body, headers)
    assert paired_total(cleared) == paired_total(before)


def test_a_member_without_keys_for_restricted_people_sees_nothing(
    client: TestClient,
    db_session: Session,
    project: Project,
    roster: support.Dataset,
    normal_user: User,
) -> None:
    add_member(
        db_session,
        project_id=project.id,
        user_id=normal_user.id,
        role="viewer",
        added_by=project.owner_id,
    )
    defined = define_dimension(db_session, project, "region", ["north", "south"])
    visible_player = next(
        stint.player
        for stint in roster.stints
        if stint.gender == GENDER and stint.season in support.SEASONS[1:]
    )
    for entity_id in roster.entity_by_player.values():
        key = "south" if entity_id == roster.entity_by_player[visible_player] else "north"
        restrict_entity(db_session, defined, entity_id, key)
    db_session.commit()
    commit_boundary(db_session)
    headers = {"Authorization": f"Bearer {_token_for(normal_user)}"}

    result = support.read_transitions(
        client, project, support.transitions_body(GENDER, support.SEASONS[1:], rows="all"), headers
    )

    assert result["rows"] == [] and result["counts"] == [] and result["membership_counts"] == []
    assert all(
        pair["moved"] == pair["stayed"] == pair["arrived"] == pair["departed"] == 0
        for pair in result["pairs"]
    )

    grant_principal(db_session, defined, AccessPrincipal("user", str(normal_user.id)), "south")
    db_session.commit()
    commit_boundary(db_session)
    partial = support.post(
        client, project, support.transitions_body(GENDER, support.SEASONS[1:], rows="all"), headers
    )
    assert partial.status_code in (200, 503), partial.text
    if partial.status_code == 200:
        assert partial.json()["effective_limit"] > 0

    grant_principal(db_session, defined, AccessPrincipal("user", str(normal_user.id)), "north")
    db_session.commit()
    commit_boundary(db_session)
    granted = support.read_transitions(
        client, project, support.transitions_body(GENDER, support.SEASONS[1:], rows="all"), headers
    )
    assert granted["rows"]


def test_a_repeated_read_is_served_from_the_read_cache_until_the_data_changes(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    roster: support.Dataset,
    disclosures: list[dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.api.ontology import entity_batch

    computed: list[int] = []
    original = entity_batch.read_timeseries_summary_cohort

    def counted(*args: Any, **kwargs: Any):
        computed.append(1)
        return original(*args, **kwargs)

    monkeypatch.setattr(entity_batch, "read_timeseries_summary_cohort", counted)
    body = support.transitions_body(GENDER, support.SEASONS[1:])

    first = support.post(admin_client, project, body)
    computed_first = len(computed)
    second = support.post(admin_client, project, body)

    assert first.status_code == second.status_code == 200
    assert "etag" in first.headers
    assert second.content == first.content
    assert len(computed) == computed_first, "the repeat is served from stored bytes"
    assert disclosures[0]["transition_rows"] == len(first.json()["summary_transitions"]["rows"])
    assert disclosures[-1] == disclosures[0], "a hit records what the computed read recorded"

    entity = db_session.get(Entity, next(iter(roster.entity_by_player.values())))
    assert entity is not None
    entity.canonical_name = "Renamed Player"
    db_session.add(entity)
    db_session.commit()
    commit_boundary(db_session)
    third = support.post(admin_client, project, body)

    assert third.status_code == 200
    assert len(computed) == computed_first + 1
    assert third.headers["etag"] != first.headers["etag"]


def test_a_new_summary_revision_rebuilds_and_is_not_served_stale_from_the_cache(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    roster: support.Dataset,
    summary_builds: SummaryWorker,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    body = support.transitions_body(GENDER, support.SEASONS[1:], rows="all", count_by=[])
    first = support.post(admin_client, project, body)
    assert support.post(admin_client, project, body).content == first.content

    # Republish with one more transfer: a returning player's last season is at a new team.
    stints = list(roster.stints)
    last, previous = support.SEASONS[-1], support.SEASONS[-2]
    mover = next(
        stint
        for stint in stints
        if stint.gender == GENDER
        and stint.season == last
        and any(s.player == stint.player and s.season == previous for s in stints)
        and sum(1 for s in stints if s.player == stint.player and s.season == last) == 1
    )
    stints[stints.index(mover)] = dataclasses.replace(mover, team="T-new")
    support.republish(db_session, project, monkeypatch, roster, stints)
    commit_boundary(db_session)

    stale = support.post(admin_client, project, body)
    with (
        tenant_scope(project.tenant_id),
        principal_scope(AccessPrincipal("user", str(project.owner_id))),
    ):
        summary_builds.build()
    rebuilt = support.post(admin_client, project, body)

    def destinations(response) -> set[tuple[str, str]]:
        rows = response.json()["summary_transitions"]["rows"]
        return {(row[1], row[6]) for row in rows if row[3] == 1}

    moved = (f"Player {mover.player}", "T-new")
    assert first.json()["summary_projection"]["status"] == "current"
    # The last complete revision answers while the new one builds, labelled stale and
    # never stored: the stored current bytes are not served for the new revision.
    assert stale.json()["summary_projection"]["status"] == "stale"
    assert "etag" not in stale.headers
    assert moved not in destinations(stale)
    assert rebuilt.json()["summary_projection"]["status"] == "current"
    assert moved in destinations(rebuilt)
    assert rebuilt.headers["etag"] != first.headers["etag"]
