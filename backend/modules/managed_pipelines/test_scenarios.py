"""Business-outcome assertions for sandbox automation runs."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from typing import Any

from backend.models.pipelines.runs import ManagedPipelineRunNode
from backend.modules.managed_pipelines.external_triggers import (
    TRIGGER_PAYLOAD_FINGERPRINT_KEY,
)

SCENARIO_FINGERPRINT_KEY = "test_scenario"


def find_test_scenario(
    scenarios: Sequence[Any] | None,
    test_case_id: str,
) -> dict[str, Any] | None:
    """Look one saved scenario up by id, ignoring malformed entries."""
    for item in scenarios or []:
        if isinstance(item, dict) and item.get("id") == test_case_id:
            return item
    return None


def scenario_run_inputs(
    scenario: dict[str, Any],
    triggers: Sequence[Any],
    *,
    base_fingerprints: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], uuid.UUID | None, str | None]:
    """Build the run inputs that make a run execute one saved test scenario.

    Stamping the scenario under ``SCENARIO_FINGERPRINT_KEY`` is what makes the
    run honour the scenario's ``node_fixtures`` (see node_fixtures.py) and
    evaluate its assertions at finalization, so a scenario run needs no
    separate execution path.

    A webhook automation is proved out by the trigger that actually drives it:
    when the workflow has exactly one enabled webhook trigger and the scenario
    carries no payload of its own, the run borrows that trigger's sample
    payload and provenance. Returns (input_fingerprints, trigger_id,
    trigger_reason); the last two are None when no webhook trigger is bound and
    the caller keeps its own default reason.
    """
    fingerprints = dict(base_fingerprints or {})
    fingerprints[SCENARIO_FINGERPRINT_KEY] = scenario
    payload = scenario.get("trigger_payload")
    if isinstance(payload, dict):
        fingerprints[TRIGGER_PAYLOAD_FINGERPRINT_KEY] = payload
    webhook_triggers = [row for row in triggers if row.enabled and row.trigger_type == "webhook"]
    if len(webhook_triggers) == 1:
        trigger = webhook_triggers[0]
        sample = (trigger.config or {}).get("test_payload")
        if isinstance(sample, dict) and TRIGGER_PAYLOAD_FINGERPRINT_KEY not in fingerprints:
            fingerprints[TRIGGER_PAYLOAD_FINGERPRINT_KEY] = dict(sample)
            return fingerprints, trigger.id, "webhook"
    return fingerprints, None, None


def evaluate_test_scenario(
    scenario: dict[str, Any], nodes: list[ManagedPipelineRunNode]
) -> dict[str, Any]:
    nodes_by_key = {node.node_key: node for node in nodes}
    results: list[dict[str, Any]] = []
    for assertion in scenario.get("assertions") or []:
        if not isinstance(assertion, dict):
            continue
        node_key = str(assertion.get("node_key") or "")
        metric = str(assertion.get("metric") or "")
        operator = str(assertion.get("operator") or "equals")
        expected = assertion.get("expected")
        node = nodes_by_key.get(node_key)
        actual = _actual_value(node, metric)
        passed = _compare(actual, expected, operator)
        results.append(
            {
                "id": str(assertion.get("id") or f"{node_key}:{metric}"),
                "label": str(assertion.get("label") or f"{node_key} {metric}"),
                "node_key": node_key,
                "metric": metric,
                "operator": operator,
                "expected": expected,
                "actual": actual,
                "passed": passed,
            }
        )
    passed_count = sum(1 for result in results if result["passed"])
    node_failures = [
        {
            "node_key": node.node_key,
            "status": node.status,
            "message": _first_error_message(node),
        }
        for node in nodes
        if node.status in ("failed", "blocked")
    ]
    # A pass has to disclose what was mocked. A scenario that mocks the step
    # its assertions cover proves nothing, and without this the verdict looks
    # identical to one where every step really ran.
    mocked = {
        node.node_key
        for node in nodes
        if isinstance(node.counts, dict) and node.counts.get("mocked")
    }
    return {
        "scenario_id": scenario.get("id"),
        "scenario_name": scenario.get("name") or "Pipeline test",
        "passed": bool(results) and passed_count == len(results),
        "mocked_nodes": sorted(mocked),
        "asserted_on_mocked_nodes": sorted(
            {result["node_key"] for result in results if result["node_key"] in mocked}
        ),
        "assertions_total": len(results),
        "assertions_passed": passed_count,
        "assertions_failed": len(results) - passed_count,
        "results": results,
        "node_failures": node_failures,
    }


def _first_error_message(node: ManagedPipelineRunNode) -> str | None:
    for sample in node.error_samples or []:
        if isinstance(sample, dict):
            message = str(sample.get("message") or "").strip()
            if message:
                return message
    return None


def sum_output_asset_row_counts(assets: Any) -> int:
    """Total ``row_count`` across a node's output assets. The shared
    definition for counts stamps and the ``row_count`` test metric so
    the two can never disagree."""
    if not isinstance(assets, list):
        return 0
    return sum(
        asset["row_count"]
        for asset in assets
        if isinstance(asset, dict) and isinstance(asset.get("row_count"), int)
    )


def _actual_value(node: ManagedPipelineRunNode | None, metric: str) -> Any:
    if node is None:
        return None
    if metric == "status":
        return node.status
    if metric == "output_count":
        return len(node.output_assets or [])
    if metric == "row_count":
        counts = node.counts or {}
        if "row_count" in counts:
            return counts["row_count"]
        if "entities" in counts:
            return counts["entities"]
        # Not every node type stamps row_count into counts (generated
        # operation_run steps historically stamped only output_count), but
        # the output assets carry the authoritative per-asset row_count -
        # read those so the metric works uniformly across node types.
        return sum_output_asset_row_counts(node.output_assets or [])
    if metric == "operation_runs":
        return (node.counts or {}).get(metric, 0)
    return None


def _compare(actual: Any, expected: Any, operator: str) -> bool:
    if operator == "equals":
        return actual == expected
    if not isinstance(actual, (int, float)) or not isinstance(expected, (int, float)):
        return False
    if operator == "at_least":
        return actual >= expected
    if operator == "at_most":
        return actual <= expected
    return False
