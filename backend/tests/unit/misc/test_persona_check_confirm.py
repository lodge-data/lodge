"""A persona check problem fails only once a later check, minutes on, still finds it."""

from __future__ import annotations

from datetime import timedelta

from backend.models.base import utcnow
from backend.modules.permissions.access_changes.model import AccessModel, Group
from backend.modules.permissions.data_access.record_source import record_name
from backend.modules.permissions.view_as.check_confirm import CONFIRM_AFTER, confirm

GAINED = {"persona_id": "p1", "persona": "Ari", "group": "entity:org", "gained": ["r1"], "lost": []}
LOST = {
    "persona_id": "p2",
    "persona": "Marj",
    "group": "datatable:*",
    "gained": [],
    "lost": ["t1"],
}
BROKEN = {"persona_id": "p1", "persona": "Ari", "group": "entity:org", "expect": "none"}


def test_a_problem_seen_for_the_first_time_is_held_for_confirming():
    now = utcnow()
    found = confirm({"violations": [BROKEN], "drift": [GAINED]}, None, now)
    assert found.failing == {"violations": [], "drift": []}
    assert found.confirming["drift"] == [{**GAINED, "first_seen": now.isoformat()}]
    assert found.confirming["violations"] == [{**BROKEN, "first_seen": now.isoformat()}]
    assert found.due_at() == now + CONFIRM_AFTER
    assert confirm({"drift": [GAINED]}, {"drift": [GAINED]}, now).due_at() is None


def test_a_problem_still_found_after_the_window_is_confirmed():
    first = utcnow()
    held = confirm({"drift": [GAINED, LOST]}, None, first)
    # Within the window it stays held, keeping when it was first seen.
    soon = confirm(
        {"drift": [GAINED, LOST]}, {"confirming": held.confirming}, first + timedelta(minutes=2)
    )
    assert soon.failing["drift"] == []
    assert {item["first_seen"] for item in soon.confirming["drift"]} == {first.isoformat()}
    # Past the window, the one still found fails the check; the one gone is dropped.
    later = confirm({"drift": [GAINED]}, {"confirming": soon.confirming}, first + CONFIRM_AFTER)
    assert later.failing["drift"] == [GAINED]
    assert later.confirming == {"violations": [], "drift": []}


def test_a_problem_already_reported_stays_reported_while_its_records_change():
    now = utcnow()
    previous = {"drift": [GAINED], "violations": [BROKEN]}
    grown = {**GAINED, "gained": ["r1", "r2"]}
    found = confirm({"violations": [BROKEN], "drift": [grown]}, previous, now)
    assert found.failing == {"violations": [BROKEN], "drift": [grown]}
    # The same persona and kind moving the other way is a new problem.
    reversed_ = {**GAINED, "gained": [], "lost": ["r9"]}
    assert confirm({"drift": [reversed_]}, previous, now).failing["drift"] == []


def test_records_are_named_by_the_column_their_kind_keeps_names_in():
    assert record_name({"asset_kind": "entity", "canonical_name": "Paylark INC"}) == "Paylark INC"
    assert record_name(
        {"asset_kind": "datatable", "display_name": "Acme Outreach Group - people"}
    ) == ("Acme Outreach Group - people")
    assert record_name({"asset_kind": "document", "title": "Contract.pdf"}) == "Contract.pdf"
    assert record_name({"asset_kind": "entity", "canonical_name": "  "}) is None
    # A relationship's type names no particular link.
    assert record_name({"asset_kind": "relationship", "relationship_type": "manages"}) is None


def test_a_record_with_no_name_is_never_shown_by_its_id():
    from backend.modules.permissions.view_as.checks import _names

    model = AccessModel()
    model.groups["datatable:*"] = Group(
        "datatable:*", "datatable", None, "data table", "data tables"
    )
    model.add_record("t1", "t1", "datatable:*", None)
    model.add_record("t2", "People", "datatable:*", None)
    assert _names(None, None, model, {"t1", "t2"}) == {  # type: ignore[arg-type]
        "t1": "An unnamed data table",
        "t2": "People",
    }
