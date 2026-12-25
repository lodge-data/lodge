"""Ordinary movement in confirmed data is accepted without asking; the rest still asks.

Uses the coaching world of ``test_access_persona_checks``: Coach T manages
Athlete 1, so Theo opens one of three athletes.
"""

from __future__ import annotations

import uuid
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.modules.permissions.access_changes.model import Person
from backend.modules.permissions.view_as import drift_causes, routine_drift
from backend.modules.permissions.view_as.drift_evidence import Evidence, Found
from backend.tests.integration.access.test_access_change_sets import _run
from backend.tests.integration.access.test_access_change_sets import world as world  # noqa: F401
from backend.tests.integration.access.test_access_persona_checks import (
    _age_confirming,
    _alerts,
    _athlete_group,
    _check,
    _confirm_after,
    _link_second_athlete,
    _state,
)
from backend.tests.integration.access.test_access_persona_checks import (  # noqa: F401
    checked as checked,
)
from backend.tests.integration.access.test_access_persona_checks import (  # noqa: F401
    confirm_at_once as confirm_at_once,
)
from backend.tests.integration.access.test_access_persona_drift_causes import (
    _rule_following,
    _sheet_drops_row,
    _sync,
)
from backend.tests.integration.access.test_access_view_as import coached as coached  # noqa: F401
from backend.tests.support.data_access import access_fixture as access_fixture  # noqa: F401

NOW = datetime(2026, 12, 1, tzinfo=UTC)


def test_one_more_athlete_from_a_link_asks_nobody(engine, owner_engine, checked, monkeypatch):
    f, ids, named = checked
    _confirm_after(monkeypatch, timedelta(minutes=5))
    _link_second_athlete(engine, f, ids)
    _run(owner_engine)
    # Seen once it is only being confirmed: access may still have been applying.
    state = _state(owner_engine, f)
    athlete = _athlete_group(state)
    assert len(state.result["confirming"]["drift"]) == 1 and state.result["routine"] == []
    assert state.baseline[named["coach"]][athlete]["ids"] == [ids["athletes"][0]]

    _age_confirming(owner_engine, f, timedelta(minutes=6))
    _run(owner_engine)

    state = _state(owner_engine, f)
    assert state.status == "passing" and state.result["drift"] == [], state.result["drift"]
    [listed] = state.result["routine"]
    assert (listed["persona"], listed["group"]) == ("Theo", athlete)
    assert (listed["gained"], listed["lost"], listed["sources"]) == (1, 0, [])
    accepted = state.baseline[named["coach"]][athlete]
    assert accepted["because"] == "confirmed_data"
    assert sorted(accepted["ids"]) == sorted(ids["athletes"][:2])
    assert _alerts(owner_engine, f) == 0
    with Session(owner_engine) as session:
        assert (
            session.execute(
                text(
                    "SELECT count(*) FROM audit_log WHERE target_id=:p "
                    "AND event_type='access.persona_checks.routine'"
                ),
                {"p": str(f.project)},
            ).scalar_one()
            == 1
        )
    # The next check has nothing new to accept and still lists it.
    state = _check(owner_engine, f)
    assert state.status == "passing" and state.result["routine"] == [listed]


def test_losing_the_last_record_still_asks_a_person(engine, owner_engine, checked):
    f, ids, named = checked
    mapping_id, _ = _sync(owner_engine, f)
    _sheet_drops_row(engine, owner_engine, f, ids, mapping_id)
    state = _state(owner_engine, f)
    [moved] = state.result["drift"]
    assert moved["persona_id"] == named["coach"] and moved["lost"] == [ids["athletes"][0]]
    assert state.status == "failing" and state.result["routine"] == []
    assert _alerts(owner_engine, f) == 1


def test_more_than_usual_still_asks_a_person(engine, owner_engine, checked, monkeypatch):
    f, ids, _ = checked
    monkeypatch.setattr(routine_drift, "FEW", 0)
    _link_second_athlete(engine, f, ids)
    _run(owner_engine)
    state = _state(owner_engine, f)
    assert state.status == "failing" and len(state.result["drift"]) == 1
    assert _alerts(owner_engine, f) == 1


@pytest.mark.parametrize(
    ("before", "gained", "lost", "already", "usual"),
    [
        (1, 1, 0, 0, True),
        (30, 5, 3, 0, True),
        (500, 40, 10, 0, True),
        # More than usual, now or together with what this week already accepted.
        (30, 11, 0, 0, False),
        (30, 5, 0, 6, False),
        (100_000, 101, 0, 0, False),
        # More than it opened, a swap for other records, most of them gone, a first one.
        (1, 5, 0, 0, False),
        (1, 1, 1, 0, False),
        (6, 0, 4, 0, False),
        (0, 1, 0, 0, False),
    ],
)
def test_usual_size(before: int, gained: int, lost: int, already: int, usual: bool) -> None:
    item = {"gained": ["r"] * gained, "lost": ["r"] * lost}
    now = {"count": before + gained - lost}
    assert routine_drift._usual_size(item, {"count": before}, now, already) is usual


def test_what_was_accepted_this_week_counts_until_a_person_looks() -> None:
    listed = [
        {"persona_id": "p", "group": "g", "gained": 4, "lost": 1, "at": NOW.isoformat()},
        {"persona_id": "p", "group": "other", "gained": 9, "lost": 0, "at": NOW.isoformat()},
    ]
    looked = {"accepted_at": (NOW + timedelta(hours=1)).isoformat()}
    assert routine_drift._already(listed, "p", "g", {}) == 5
    assert routine_drift._already(listed, "p", "g", looked) == 0


def test_only_the_same_records_seen_twice_count_as_seen() -> None:
    item = {"persona_id": "p", "group": "g", "gained": ["a"], "lost": []}
    assert routine_drift.seen_before(item, {"confirming": {"drift": [item]}})
    assert routine_drift.seen_before(item, {"drift": [{**item, "gained": ["a", "b"]}]})
    assert not routine_drift.seen_before({**item, "gained": ["b"]}, {"drift": [item]})
    assert not routine_drift.seen_before(item, None)


def _item(group: str, rid: str, by_data: bool) -> dict:
    return {
        "persona_id": "p",
        "persona": "Persona",
        "group": group,
        "gained": [rid],
        "lost": [],
        "explanations": {rid: {"moved_by_data": by_data, "cause": None}},
    }


@pytest.mark.parametrize("by_data", [True, False])
def test_a_link_follows_the_record_it_joins(monkeypatch, by_data: bool) -> None:
    monkeypatch.setattr(routine_drift, "_endpoints", lambda *_: {"link": ("a", "b")})
    counts = {"p": {"entity:athlete": {"count": 3}, "relationship:manages": {"count": 3}}}
    items = [_item("relationship:manages", "link", False), _item("entity:athlete", "a", by_data)]
    routine, unusual = routine_drift.split_routine(None, uuid.uuid4(), items, counts, counts, [])
    assert len(routine) == (2 if by_data else 0) and len(unusual) == (0 if by_data else 2)


def test_a_first_kind_of_link_is_for_a_person(monkeypatch) -> None:
    monkeypatch.setattr(routine_drift, "_endpoints", lambda *_: {"link": ("a", "b")})
    before = {"p": {"entity:athlete": {"count": 3}, "relationship:manages": {"count": 0}}}
    now = {"p": {"entity:athlete": {"count": 4}, "relationship:manages": {"count": 1}}}
    items = [_item("relationship:manages", "link", False), _item("entity:athlete", "a", True)]
    routine, unusual = routine_drift.split_routine(None, uuid.uuid4(), items, before, now, [])
    assert [item["group"] for item in routine] == ["entity:athlete"]
    assert [item["group"] for item in unusual] == ["relationship:manages"]


def test_only_data_the_rules_read_counts_as_the_cause() -> None:
    record, other, key = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    rule = _rule_following("manages")
    link = Evidence(
        "link_added", NOW, (record, other), relationship_type="manages", from_id=other, to_id=record
    )
    unread = Evidence("link_added", NOW, (record, other), relationship_type="likes")
    changed = Evidence("requirement_changed", NOW, (record,))
    sheet_id = uuid.uuid4()
    value = Evidence("value_changed", NOW, (record,), name="school", mapping_id=sheet_id)
    by_hand = Evidence("value_changed", NOW, (record,), name="school")
    grant = Evidence("grant_added", NOW, principal="user:bob", key_id=key)
    person = Person(kind="user", principal_id="bob-persona", name="Bob")
    bob = drift_causes.Subject("Bob", person, "user:bob", frozenset())

    def by_data(cause: Evidence, keys: list, **found) -> bool:
        ctx = drift_causes.Context(None, {rule.id: rule}, {}, Found(since=NOW, **found), {})
        return drift_causes.moved_by_data(str(record), cause, keys, bob, ctx)

    assert by_data(link, [key])
    # A new record a sheet made, not one made by hand.
    sheet = Evidence("record_added", NOW, (record,), mapping_id=sheet_id)
    assert by_data(sheet, [])
    assert not by_data(sheet, [], values=[by_hand])
    assert not by_data(Evidence("record_added", NOW, (record,)), [])
    # What moved a requirement, named instead of it.
    assert by_data(link, [], ended=[changed])
    assert by_data(value, [], ended=[changed], values=[value])
    assert not by_data(value, [], values=[value])
    assert not by_data(by_hand, [], ended=[changed], values=[by_hand])
    assert not by_data(value, [], ended=[changed], values=[value, by_hand])
    # A link a sync may only have rewritten.
    assert not by_data(replace(link, rewritten=True), [key])
    # A guess from the record's own history, a link no rule follows, or a grant.
    assert not by_data(link, [])
    assert not by_data(changed, [key])
    assert not by_data(changed, [key], ended=[changed], values=[value])
    assert not by_data(unread, [key])
    assert not by_data(grant, [key])
    # Given a grant by hand meanwhile, that may be what moved it.
    assert not by_data(link, [key], added=[grant])
    # Once a rule was edited, the edit may be what moved it.
    edited = Evidence("updated", NOW)
    assert not by_data(link, [key], rule_edits=[edited])
    # Nor once this persona stands for somebody else.
    for persona, trusted in (("bob-persona", False), ("another", True)):
        edit = SimpleNamespace(source_id=persona)
        assert by_data(link, [key], persona_edits=[edit]) is trusted

    # An edit made while the record was held counts, whichever window named the cause.
    def context(**found) -> drift_causes.Context:
        return drift_causes.Context(None, {rule.id: rule}, {}, Found(since=NOW, **found), {})

    asked = (str(record), link, [key], bob, context())
    assert drift_causes.moved_by_data(*asked, context())
    assert not drift_causes.moved_by_data(*asked, context(rule_edits=[edited]))
