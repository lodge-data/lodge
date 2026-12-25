from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from backend.models.pipelines.schemas import ManagedPipelineDefinitionUpdate
from backend.modules.managed_pipelines.external_triggers import (
    TRIGGER_PAYLOAD_FINGERPRINT_KEY,
)
from backend.modules.managed_pipelines.test_scenarios import (
    SCENARIO_FINGERPRINT_KEY,
    evaluate_test_scenario,
    find_test_scenario,
    scenario_run_inputs,
)


def test_evaluate_test_scenario_reports_business_outcomes() -> None:
    nodes = [
        SimpleNamespace(
            node_key="scope_shipments",
            status="succeeded",
            counts={"row_count": 2},
            output_assets=[{"row_count": 2}],
        ),
        SimpleNamespace(
            node_key="reassign_shipments",
            status="succeeded",
            counts={"operation_runs": 2},
            output_assets=[],
        ),
    ]
    scenario = {
        "id": "unit-134-breakdown",
        "name": "Unit 134 breakdown",
        "assertions": [
            {
                "id": "scoped-two",
                "label": "Only two affected shipments were selected",
                "node_key": "scope_shipments",
                "metric": "row_count",
                "operator": "equals",
                "expected": 2,
            },
            {
                "id": "reassigned-two",
                "label": "Both affected shipments were reassigned",
                "node_key": "reassign_shipments",
                "metric": "operation_runs",
                "operator": "equals",
                "expected": 2,
            },
        ],
    }

    report = evaluate_test_scenario(scenario, nodes)  # type: ignore[arg-type]

    assert report["passed"] is True
    assert report["assertions_passed"] == 2
    assert report["assertions_failed"] == 0


def test_evaluate_test_scenario_fails_missing_or_empty_results() -> None:
    report = evaluate_test_scenario(
        {
            "id": "missing-work",
            "name": "Missing work must fail",
            "assertions": [
                {
                    "id": "must-find-one",
                    "node_key": "find_truck",
                    "metric": "row_count",
                    "operator": "at_least",
                    "expected": 1,
                }
            ],
        },
        [],
    )

    assert report["passed"] is False
    assert report["assertions_failed"] == 1
    assert report["results"][0]["actual"] is None


def test_definition_rejects_test_scenario_without_assertions() -> None:
    with pytest.raises(ValidationError, match="requires assertions"):
        ManagedPipelineDefinitionUpdate(
            test_scenarios=[
                {
                    "id": "empty",
                    "name": "Empty scenario",
                    "trigger_payload": {"truck_id": "unit_134"},
                    "assertions": [],
                }
            ]
        )


def test_row_count_uses_ontology_entity_count() -> None:
    report = evaluate_test_scenario(
        {
            "id": "ontology-match",
            "name": "Ontology match",
            "assertions": [
                {
                    "id": "one-truck",
                    "node_key": "find_truck",
                    "metric": "row_count",
                    "operator": "equals",
                    "expected": 1,
                }
            ],
        },
        [
            SimpleNamespace(
                node_key="find_truck",
                status="succeeded",
                counts={"entities": 1},
                output_assets=[],
            )
        ],
    )  # type: ignore[arg-type]

    assert report["passed"] is True
    assert report["results"][0]["actual"] == 1


def test_row_count_falls_back_to_output_asset_rows() -> None:
    """Generated operation_run steps stamp only output_count into counts;
    the metric must read the output assets' authoritative row_count so a
    detector that produced rows never evaluates as 0 (the Wisconsin
    ticket-pacing false failure)."""
    nodes = [
        SimpleNamespace(
            node_key="detect_ticket_pacing",
            status="succeeded",
            counts={"phase": "complete", "output_count": 1, "test_run": True},
            output_assets=[
                {"role": "ticket_pacing_detections", "row_count": 1, "rows": [{}]},
                {"role": "ignored_non_dict_row_count", "row_count": "n/a"},
            ],
        ),
    ]
    scenario = {
        "id": "pacing",
        "name": "Pacing detector produces a row",
        "assertions": [
            {
                "id": "pacing-row",
                "label": "Ticket pacing detections produced",
                "node_key": "detect_ticket_pacing",
                "metric": "row_count",
                "operator": "equals",
                "expected": 1,
            },
        ],
    }

    report = evaluate_test_scenario(scenario, nodes)  # type: ignore[arg-type]

    assert report["passed"] is True
    assert report["results"][0]["actual"] == 1


def test_row_count_counts_key_still_wins_over_assets() -> None:
    nodes = [
        SimpleNamespace(
            node_key="transform",
            status="succeeded",
            counts={"row_count": 3},
            output_assets=[{"row_count": 99}],
        ),
    ]
    scenario = {
        "id": "counts-priority",
        "name": "Counts key wins",
        "assertions": [
            {
                "id": "rows",
                "label": "rows",
                "node_key": "transform",
                "metric": "row_count",
                "operator": "equals",
                "expected": 3,
            },
        ],
    }

    report = evaluate_test_scenario(scenario, nodes)  # type: ignore[arg-type]

    assert report["passed"] is True


def _webhook_trigger(test_payload):
    return SimpleNamespace(
        id="trigger-1",
        enabled=True,
        trigger_type="webhook",
        config={"test_payload": test_payload},
    )


def test_scenario_run_inputs_stamps_the_scenario_and_its_payload() -> None:
    """The scenario fingerprint is what applies node_fixtures and triggers
    assertion evaluation, so both callers must produce it identically."""
    scenario = {"id": "s1", "trigger_payload": {"from": "scenario"}}

    fingerprints, trigger_id, trigger_reason = scenario_run_inputs(scenario, [])

    assert fingerprints[SCENARIO_FINGERPRINT_KEY] is scenario
    assert fingerprints[TRIGGER_PAYLOAD_FINGERPRINT_KEY] == {"from": "scenario"}
    assert trigger_id is None
    assert trigger_reason is None


def test_a_scenario_payload_wins_over_a_webhook_sample() -> None:
    """Every scenario saved through ManagedPipelineDefinitionUpdate carries a
    dict trigger_payload, so this is the path real scenarios take: the lone
    webhook trigger is not borrowed when the scenario states its own payload."""
    scenario = {"id": "s1", "trigger_payload": {"from": "scenario"}}

    fingerprints, trigger_id, trigger_reason = scenario_run_inputs(
        scenario, [_webhook_trigger({"from": "webhook"})]
    )

    assert fingerprints[TRIGGER_PAYLOAD_FINGERPRINT_KEY] == {"from": "scenario"}
    assert trigger_id is None
    assert trigger_reason is None


def test_a_payloadless_scenario_borrows_the_lone_webhook_trigger() -> None:
    """Legacy rows written before trigger_payload was required still resolve
    the way the HTTP contract resolves them."""
    scenario = {"id": "s1"}

    fingerprints, trigger_id, trigger_reason = scenario_run_inputs(
        scenario, [_webhook_trigger({"from": "webhook"})]
    )

    assert fingerprints[TRIGGER_PAYLOAD_FINGERPRINT_KEY] == {"from": "webhook"}
    assert trigger_id == "trigger-1"
    assert trigger_reason == "webhook"


def test_two_webhook_triggers_are_ambiguous_so_neither_is_bound() -> None:
    scenario = {"id": "s1"}

    fingerprints, trigger_id, trigger_reason = scenario_run_inputs(
        scenario,
        [_webhook_trigger({"from": "a"}), _webhook_trigger({"from": "b"})],
    )

    assert TRIGGER_PAYLOAD_FINGERPRINT_KEY not in fingerprints
    assert trigger_id is None
    assert trigger_reason is None


def test_find_test_scenario_ignores_malformed_entries() -> None:
    assert find_test_scenario(["not-a-dict", {"id": "s1"}], "s1") == {"id": "s1"}
    assert find_test_scenario([{"id": "s1"}], "missing") is None
    assert find_test_scenario(None, "s1") is None


def test_the_verdict_discloses_which_steps_were_mocked() -> None:
    """A pass earned by mocking is not the same as a pass earned by running.

    Without this the two verdicts are indistinguishable, and a scenario that
    mocks the very step it asserts on reads as green.
    """
    nodes = [
        SimpleNamespace(
            node_key="query_packets",
            status="succeeded",
            counts={"row_count": 3, "mocked": True},
            output_assets=[{"row_count": 3}],
        ),
        SimpleNamespace(
            node_key="quality_check",
            status="succeeded",
            counts={"row_count": 3},
            output_assets=[{"row_count": 3}],
        ),
    ]
    scenario = {
        "id": "s1",
        "name": "Packet lifecycle",
        "assertions": [
            {
                "id": "a1",
                "label": "Three packets were checked",
                "node_key": "quality_check",
                "metric": "row_count",
                "operator": "equals",
                "expected": 3,
            },
            {
                "id": "a2",
                "label": "Three packets were found",
                "node_key": "query_packets",
                "metric": "row_count",
                "operator": "equals",
                "expected": 3,
            },
        ],
    }

    report = evaluate_test_scenario(scenario, nodes)  # type: ignore[arg-type]

    assert report["passed"] is True
    assert report["mocked_nodes"] == ["query_packets"]
    # a2 asserts on a mocked step, so it proves nothing about real behaviour.
    assert report["asserted_on_mocked_nodes"] == ["query_packets"]


def test_a_fully_executed_run_reports_no_mocks() -> None:
    nodes = [
        SimpleNamespace(
            node_key="scope",
            status="succeeded",
            counts={"row_count": 1},
            output_assets=[{"row_count": 1}],
        ),
    ]
    scenario = {
        "id": "s2",
        "name": "Live",
        "assertions": [
            {
                "id": "a1",
                "label": "One row",
                "node_key": "scope",
                "metric": "row_count",
                "operator": "equals",
                "expected": 1,
            },
        ],
    }

    report = evaluate_test_scenario(scenario, nodes)  # type: ignore[arg-type]

    assert report["mocked_nodes"] == []
    assert report["asserted_on_mocked_nodes"] == []
