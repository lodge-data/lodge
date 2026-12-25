"""Unit tests for the operation decision-provenance chain assembler.

The pipeline branch is exercised against real run data elsewhere; these pin the
dispatch (manual/agent/pipeline routing), the humanize label helper, and the
chain shape so the UI contract stays stable."""

from __future__ import annotations

from types import SimpleNamespace

from backend.modules.ontology.operations.provenance import (
    _counts_summary,
    _first_clause,
    _function_finding,
    _humanize,
    _pluralize,
    _query_summary,
    build_operation_provenance_chain,
)


def _node(node_type, counts):
    return SimpleNamespace(node_type=node_type, counts=counts)


def _def(node_type, config):
    return SimpleNamespace(node_type=node_type, config=config)


def _run_node(node_type, output_assets):
    return SimpleNamespace(node_type=node_type, output_assets=output_assets)


def _run(**kw):
    base = {
        "managed_pipeline_run_id": None,
        "managed_pipeline_run_node_id": None,
        "proposed_by_kind": "user",
        "source_refs": [],
    }
    base.update(kw)
    return SimpleNamespace(**base)


def test_manual_origin_is_a_flat_chain() -> None:
    # No pipeline + user proposer -> manual origin, no steps, depth 0.
    # The manual branch never touches the session.
    result = build_operation_provenance_chain(None, run=_run(proposed_by_kind="user"))
    assert result["origin"] == "manual"
    assert result["steps"] == []
    assert result["depth"] == 0
    assert "summary" in result


def test_humanize_derives_readable_label_from_node_key() -> None:
    assert (
        _humanize("agent-find_wisconsin_large_uncontacted_churches")
        == "Find wisconsin large uncontacted churches"
    )
    assert _humanize("operator_review_notification") == "Operator review notification"


def test_chain_shape_keys_present_for_manual() -> None:
    result = build_operation_provenance_chain(None, run=_run())
    assert set(result) >= {"origin", "summary", "steps", "depth"}


def test_counts_summary_phrases_by_node_type() -> None:
    # A query hop states how many records it matched...
    assert _counts_summary(_node("ontology_query", {"entities": 90})) == "Matched 90 records"
    # ...a monitor hop what it produced...
    assert _counts_summary(_node("function_run", {"row_count": 3})) == "Produced 3 results"


def test_counts_summary_ignores_boolean_flags_and_empty_counts() -> None:
    # ``test_run`` is a bool, not a count, so it must never be read as "1".
    assert _counts_summary(_node("ontology_query", {"test_run": True})) is None
    assert _counts_summary(_node("ontology_query", {})) is None
    assert _counts_summary(_node("", None)) is None


def test_pluralize_common_endings() -> None:
    assert _pluralize("game") == "games"
    assert _pluralize("activation") == "activations"
    assert _pluralize("ticket price zone") == "ticket price zones"
    assert _pluralize("class") == "classes"
    assert _pluralize("obligation entity") == "obligation entities"


def test_first_clause_takes_first_sentence_and_caps() -> None:
    assert _first_clause("Week 3 is 42% sold. It has 6 lagging zones.") == "Week 3 is 42% sold"
    long = "a " * 200
    out = _first_clause(long)
    assert out.endswith("…") and len(out) <= 162


def test_query_summary_states_entity_type_state_and_count() -> None:
    # A query step reads as "what it looked for + how much it found".
    zones = _def(
        "ontology_query",
        {"entity_types": ["ticket_price_zone"], "object_state": {"values": ["lagging"]}},
    )
    assert (
        _query_summary(zones, _node("ontology_query", {"entities": 90}))
        == "90 ticket price zones (lagging)"
    )
    # No state filter -> just count + type.
    acts = _def("ontology_query", {"entity_types": ["activation"]})
    assert _query_summary(acts, _node("ontology_query", {"entities": 321})) == "321 activations"
    # Multiple states are listed.
    posts = _def(
        "ontology_query",
        {
            "entity_types": ["staffing_post"],
            "object_state": {"values": ["planned", "understaffed"]},
        },
    )
    assert (
        _query_summary(posts, _node("ontology_query", {"entities": 105}))
        == "105 staffing posts (planned, understaffed)"
    )
    # Non-query nodes and configs without entity types opt out.
    assert _query_summary(_def("function_run", {}), _node("function_run", {})) is None
    assert (
        _query_summary(_def("ontology_query", {}), _node("ontology_query", {"entities": 5}))
        is None
    )


def test_function_finding_surfaces_output_rationale_for_function_run_only() -> None:
    rationale = "Roving EMS teams are 2 staff short for the Week 1 game"
    asset = {"preview_rows": [{"parameters": {"rationale": rationale}}]}
    assert _function_finding(_run_node("function_run", [asset])) == rationale
    # No rows / no rationale -> None (falls through to the count phrasing).
    assert _function_finding(_run_node("function_run", [])) is None
    assert _function_finding(_run_node("function_run", [{"preview_rows": [{}]}])) is None
