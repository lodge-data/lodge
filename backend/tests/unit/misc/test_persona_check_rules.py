"""The rules of the persona check: expectations, drift, and when a check is due."""

from __future__ import annotations

from datetime import timedelta

import pytest

from backend.models.access.view_as import AccessCheckState
from backend.models.base import utcnow
from backend.modules.permissions.view_as.checks import SCHEDULE_EVERY, due_trigger
from backend.modules.permissions.view_as.expectations import (
    Expectation,
    ExpectationError,
    drift,
    entry,
    fingerprint,
    parse_expectations,
)

EVERY = {"a", "b", "c"}


def test_expectations_are_validated_and_deduplicated_by_kind():
    parsed = parse_expectations(
        [
            {"group": "entity:invoice", "expect": "none"},
            {"group": "entity:athlete", "expect": "at_most", "max": 51},
        ]
    )
    assert [item.as_json() for item in parsed] == [
        {"group": "entity:invoice", "expect": "none"},
        {"group": "entity:athlete", "expect": "at_most", "max": 51},
    ]


@pytest.mark.parametrize(
    "raw",
    [
        [{"group": "invoice", "expect": "none"}],
        [{"group": "galaxy:invoice", "expect": "none"}],
        [{"group": "entity:invoice", "expect": "never"}],
        [{"group": "entity:invoice", "expect": "at_most"}],
        [{"group": "entity:invoice", "expect": "at_most", "max": -1}],
        [{"group": "entity:invoice", "expect": "at_most", "max": True}],
        [{"group": "entity:invoice", "expect": "none", "max": 3}],
        [
            {"group": "entity:invoice", "expect": "none"},
            {"group": "entity:invoice", "expect": "all"},
        ],
    ],
)
def test_expectations_that_cannot_be_checked_are_refused(raw):
    with pytest.raises(ExpectationError):
        parse_expectations(raw)


def test_each_expectation_names_the_records_that_break_it():
    assert Expectation("entity:x", "none").broken({"b", "a"}, EVERY) == ["a", "b"]
    assert Expectation("entity:x", "none").broken(set(), EVERY) is None
    assert Expectation("entity:x", "all").broken({"a"}, EVERY) == ["b", "c"]
    assert Expectation("entity:x", "all").broken(EVERY, EVERY) is None
    assert Expectation("entity:x", "at_most", 1).broken({"a", "b"}, EVERY) == ["a", "b"]
    assert Expectation("entity:x", "at_most", 2).broken({"a", "b"}, EVERY) is None
    # Opening none when some were expected is broken, with no record to name.
    assert Expectation("entity:x", "some").broken(set(), EVERY) == []
    assert Expectation("entity:x", "some").broken({"a"}, EVERY) is None


def test_a_snapshot_keeps_ids_only_when_the_persona_opens_some():
    assert entry(set(), EVERY, "t")["coverage"] == "none"
    assert entry(EVERY, EVERY, "t") == {
        "coverage": "all",
        "ids": [],
        "count": 3,
        "total": 3,
        "as_of": "t",
    }
    assert entry({"b"}, EVERY, "t")["ids"] == ["b"]
    assert entry(set(), set(), "t")["coverage"] == "none"


def test_accepted_none_or_all_drifts_on_any_record_new_or_old():
    none, every = entry(set(), EVERY, "t"), entry(EVERY, EVERY, "t")
    assert drift(none, {"d"}, EVERY | {"d"}, {"d"}).gained == ["d"]
    assert drift(every, EVERY, EVERY | {"d"}, {"d"}).lost == ["d"]
    assert not drift(every, EVERY | {"d"}, EVERY | {"d"}, {"d"})


def test_accepted_some_drifts_on_existing_records_only():
    some = entry({"a"}, EVERY, "t")
    # A record created since follows the rules' pattern; it is not drift.
    assert not drift(some, {"a", "d"}, EVERY | {"d"}, {"d"})
    # An existing record newly opened is drift.
    assert drift(some, {"a", "b"}, EVERY, set()).gained == ["b"]
    # An accepted record no longer opened is drift, unless it was deleted.
    assert drift(some, set(), EVERY, set()).lost == ["a"]
    assert not drift(some, set(), {"b", "c"}, set())


def test_fingerprint_changes_with_what_is_wrong_and_is_none_when_nothing_is():
    assert fingerprint([], []) is None
    one = [{"persona_id": "p", "group": "entity:x", "gained": ["a"], "lost": []}]
    two = [{"persona_id": "p", "group": "entity:x", "gained": ["a", "b"], "lost": []}]
    assert fingerprint([], one) == fingerprint([], [dict(one[0], persona="renamed")])
    assert fingerprint([], one) != fingerprint([], two)


def _state(**values) -> AccessCheckState:
    return AccessCheckState(project_id=None, **values)  # type: ignore[arg-type]


def test_a_check_is_due_after_access_settles_daily_and_after_a_deploy():
    now = utcnow()
    recent = now - timedelta(minutes=5)
    assert due_trigger(_state(), now=now, git_sha=None, is_settled=lambda: True) == "schedule"
    changed = _state(checked_at=recent, dirty_since=recent, git_sha="abc")
    assert due_trigger(changed, now=now, git_sha="abc", is_settled=lambda: True) == "access_changed"
    # Still applying: wait, rather than check a half-applied state.
    assert due_trigger(changed, now=now, git_sha="abc", is_settled=lambda: False) is None
    stale = _state(checked_at=now - SCHEDULE_EVERY, git_sha="abc")
    assert due_trigger(stale, now=now, git_sha="abc", is_settled=lambda: True) == "schedule"
    deployed = _state(checked_at=recent, git_sha="abc")
    assert due_trigger(deployed, now=now, git_sha="def", is_settled=lambda: True) == "deploy"
    assert due_trigger(deployed, now=now, git_sha="abc", is_settled=lambda: True) is None
    # A stack without a build identity never treats a restart as a deploy.
    assert due_trigger(deployed, now=now, git_sha=None, is_settled=lambda: True) is None
