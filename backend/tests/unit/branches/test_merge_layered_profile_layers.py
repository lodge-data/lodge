"""The merged profile layers: the ledger wins, member-held and unledgered values stay."""

from __future__ import annotations

from backend.modules.project_branches.merge_layered_profile_layers import (
    Held,
    merged_actions,
    merged_overrides,
)


def test_ledger_value_replaces_a_stale_copy() -> None:
    live = {"summary": "stale", "properties": {"arena": "Old"}}
    folded = {"summary": "newer", "properties": {"arena": "New"}, "updated_at": "t2"}
    assert merged_overrides(live, folded, Held()) == folded


def test_member_held_values_are_kept() -> None:
    live = {"summary": "from a member", "properties": {"arena": "member", "city": "stale"}}
    folded = {"summary": "own", "properties": {"arena": "own", "city": "Madison"}}
    held = Held(summary=True, override_properties=frozenset({"arena"}))
    assert merged_overrides(live, folded, held) == {
        "summary": "from a member",
        "properties": {"arena": "member", "city": "Madison"},
    }


def test_a_value_the_ledger_has_no_row_for_is_never_dropped() -> None:
    live = {"display_name": "Unledgered", "properties": {"legacy": 1}}
    assert merged_overrides(live, {}, Held()) == live
    assert merged_actions({"properties": {"legacy": 1}, "provenance": {}}, {}, Held()) == {
        "properties": {"legacy": 1},
        "provenance": {},
    }


def test_agreeing_layers_are_unchanged() -> None:
    live = {"summary": "same", "updated_at": "t1"}
    actions = {"properties": {"lat": 1.0}, "provenance": {"lat": {"operation_run_id": None}}}
    assert merged_overrides(live, dict(live), Held()) == live
    assert merged_actions(actions, dict(actions), Held()) == actions
    assert merged_actions({}, {}, Held()) == {}


def test_held_action_values_are_kept() -> None:
    live = {"properties": {"lat": 1.0}, "provenance": {"lat": {"run": "member"}}}
    folded = {"properties": {"lat": 2.0}, "provenance": {"lat": {"run": "own"}}}
    held = Held(action_properties=frozenset({"lat"}), action_provenance=frozenset({"lat"}))
    assert merged_actions(live, folded, held) == live
