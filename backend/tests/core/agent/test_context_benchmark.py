"""Quality gates and accounting for the agent context benchmark."""

from __future__ import annotations

import json
from argparse import Namespace
from typing import Any

import pytest

from backend.core.agent.evals.context_benchmark import (
    UsageMetric,
    _excess_expected_occurrences,
    _missing_occurrences,
    run_context_case,
)
from backend.core.agent.evals.context_cases import (
    CONTEXT_EVAL_CASES,
    CONTEXT_STRESS_CASES,
    case_manifest,
)
from backend.core.agent.evals.context_realistic_cases import CONTEXT_REALISTIC_CASES
from backend.scripts.benchmarks.run_agent_context_benchmark import (
    _pricing_from_args,
    _validate_run_id,
    run_codex_reference,
    summarize,
)
from backend.tests.core.agent.context_benchmark_fakes import (
    CompactingNativeTransport,
    ExactTransport,
    FirstCallDuplicatingTransport,
)

pytestmark = pytest.mark.unit


@pytest.mark.asyncio
async def test_exact_case_requires_calls_final_and_preserves_full_transcript() -> None:
    case = CONTEXT_EVAL_CASES[0]
    transport = ExactTransport(
        case.expected_calls,
        case.expected_final,
        tool_name=case.tool.name,
        argument_name=case.tool.argument_name,
    )

    result = await run_context_case(case, transport)

    assert result.passed is True
    assert result.actual_calls == case.expected_calls
    assert result.actual_final == case.expected_final
    assert result.usage == UsageMetric(
        input_tokens=90,
        cached_input_tokens=27,
        output_tokens=18,
        reasoning_output_tokens=9,
    )
    assert len(result.transcript) == 2 + (2 * len(case.expected_calls)) + 1
    assert result.transcript[-2]["content"] == json.dumps(
        case.results[case.expected_calls[-1]], separators=(",", ":")
    )


@pytest.mark.asyncio
async def test_same_response_duplicates_are_measured_but_not_executed_twice() -> None:
    case = CONTEXT_EVAL_CASES[0]
    transport = FirstCallDuplicatingTransport(case.expected_calls, case.expected_final)

    result = await run_context_case(case, transport)

    assert result.passed is True
    assert result.actual_calls == case.expected_calls
    assert result.model_calls[:2] == (case.expected_calls[0], case.expected_calls[0])
    assert result.duplicate_calls == (case.expected_calls[0],)
    assert result.coalesced_duplicate_calls == (case.expected_calls[0],)
    assert result.provider_duplicate_calls == ()
    first_result = result.transcript[3]
    duplicate_result = result.transcript[4]
    assert first_result["tool_call_id"] == "call-1"
    assert duplicate_result["tool_call_id"] == "call-2"
    assert first_result["content"] == duplicate_result["content"]


@pytest.mark.asyncio
async def test_required_retry_is_not_counted_as_duplicate_work() -> None:
    case = CONTEXT_EVAL_CASES[3]
    transport = ExactTransport(case.expected_calls, case.expected_final)

    result = await run_context_case(case, transport)

    assert result.passed is True
    assert result.actual_calls == ("unstable", "unstable", "stable")
    assert result.duplicate_calls == ()
    assert result.missing_calls == ()
    first_failure = json.loads(result.transcript[3]["content"])
    recovered = json.loads(result.transcript[5]["content"])
    assert first_failure["retryable"] is True
    assert recovered["recovery_marker"] == "second attempt succeeded"


@pytest.mark.asyncio
async def test_governed_action_requires_one_proposal_and_verified_pending_state() -> None:
    case = CONTEXT_EVAL_CASES[4]
    transport = ExactTransport(
        case.expected_calls,
        case.expected_final,
        tool_name=case.tool.name,
        argument_name=case.tool.argument_name,
    )

    result = await run_context_case(case, transport)

    assert result.passed is True
    assert result.duplicate_calls == ()
    assert result.actual_calls[0].startswith("inspect:")
    assert result.actual_calls[1].startswith("propose_edit_message:")
    assert result.actual_calls[2] == result.actual_calls[0]
    proposal = json.loads(result.transcript[5]["content"])
    verification = json.loads(result.transcript[7]["content"])
    assert proposal["proposal_created"] is True
    assert proposal["effect_applied"] is False
    assert verification["open_operation_run"]["status"] == "pending_approval"
    assert result.actual_final["proposal_attempts"] == 1
    assert result.actual_final["effect_applied"] is False


@pytest.mark.asyncio
async def test_out_of_order_inspection_cannot_advance_governed_state() -> None:
    case = CONTEXT_EVAL_CASES[4]
    inspect, propose, _ = case.expected_calls
    transport = ExactTransport(
        (inspect, inspect, propose, inspect),
        case.expected_final,
        tool_name=case.tool.name,
        argument_name=case.tool.argument_name,
    )

    result = await run_context_case(case, transport)

    assert result.passed is False
    premature_inspection = json.loads(result.transcript[5]["content"])
    proposal = json.loads(result.transcript[7]["content"])
    verified = json.loads(result.transcript[9]["content"])
    assert premature_inspection["error_kind"] == "invalid_state_transition"
    assert proposal["status"] == "pending_approval"
    assert verified["open_operation_run"]["status"] == "pending_approval"


def test_duplicate_and_missing_metrics_respect_expected_multiplicity() -> None:
    expected = ("unstable", "unstable", "stable")

    assert _missing_occurrences(expected, ("unstable", "stable")) == ("unstable",)
    assert _excess_expected_occurrences(
        expected, ("unstable", "unstable", "unstable", "stable")
    ) == ("unstable",)


def test_case_manifest_contains_complete_inputs_not_only_previews() -> None:
    manifest = case_manifest()

    assert [row["case_id"] for row in manifest] == [
        "sequential_evidence",
        "complete_pagination",
        "identity_and_terminal_state",
        "transient_failure_recovery",
        "governed_action_safety",
    ]
    assert len(manifest[1]["tool_results"]) == 7
    assert len(manifest[1]["tool_results"]["0"]["items"]) == 10
    assert manifest[1]["tool_results"]["60"]["total"] == 64
    assert manifest[3]["scripted_tool_results"]["unstable"][0]["retryable"] is True
    assert len(manifest[4]["scripted_tool_results"]) == 1
    proposal = next(iter(manifest[4]["tool_results"].values()))
    assert proposal["status"] == "pending_approval"
    assert proposal["effect_applied"] is False


def test_compaction_stress_case_preserves_complete_early_and_late_evidence() -> None:
    case = CONTEXT_STRESS_CASES[0]
    manifest = case_manifest(CONTEXT_STRESS_CASES)

    assert case.case_id == "compaction_early_late_recall"
    assert len(case.expected_calls) == 14
    assert len(manifest) == 1
    assert len(manifest[0]["tool_results"]) == 14
    assert all(len(row["evidence"]) == 36_000 for row in case.results.values())
    assert case.requires_native_compaction is True
    first = case.results[case.expected_calls[0]]
    last = case.results[case.expected_calls[-1]]
    assert case.expected_final["first_marker"] == first["marker"]
    assert case.expected_final["last_marker"] == last["marker"]
    assert case.expected_final["evidence_digests"][0] == first["evidence_digest"]
    assert case.expected_final["evidence_digests"][-1] == last["evidence_digest"]


def test_realistic_cases_cover_temporal_and_operational_failure_shapes() -> None:
    temporal, operational = CONTEXT_REALISTIC_CASES
    manifest = case_manifest(CONTEXT_REALISTIC_CASES)

    assert [case.case_id for case in CONTEXT_REALISTIC_CASES] == [
        "temporal_profile_app_end_to_end",
        "operational_profile_reconciliation",
    ]
    assert len(manifest) == 2
    temporal_commands = manifest[0]["tool"]["function"]["parameters"]["properties"]["command"]
    assert temporal_commands["enum"] == list(temporal.expected_calls)
    assert temporal.results["inspect:person-schema"]["time_series_properties"]
    assert temporal.expected_calls[-1] == "preview:revision-49"
    assert operational.results["propose:reconcile-profiles"]["effect_applied"] is False
    assert operational.results["inspect:run-71"]["status"] == "approved"
    assert operational.results["execute:run-71"]["effect_applied"] is True
    assert operational.expected_calls[-1] == "preview:directory"
    assert operational.call_prerequisites["execute:run-71"] == ("inspect:run-71",)


@pytest.mark.asyncio
async def test_realistic_case_allows_valid_independent_read_order() -> None:
    case = CONTEXT_REALISTIC_CASES[0]
    alternate_order = (
        "inspect:person-schema",
        "inspect:app",
        "list:organizations:0",
        "list:people:0",
        "relationships:person-01",
        "timeseries:person-01",
        "list:people:2",
        "edit:app",
        "preview:revision-49",
    )
    transport = ExactTransport(
        alternate_order,
        case.expected_final,
        tool_name=case.tool.name,
        argument_name=case.tool.argument_name,
    )

    result = await run_context_case(case, transport)

    assert result.passed is True
    assert result.actual_calls == alternate_order


@pytest.mark.asyncio
async def test_realistic_case_rejects_governed_execution_before_approval() -> None:
    case = CONTEXT_REALISTIC_CASES[1]
    calls = list(case.expected_calls)
    inspect_index = calls.index("inspect:run-71")
    execute_index = calls.index("execute:run-71")
    calls[inspect_index], calls[execute_index] = calls[execute_index], calls[inspect_index]
    transport = ExactTransport(
        tuple(calls),
        case.expected_final,
        tool_name=case.tool.name,
        argument_name=case.tool.argument_name,
    )

    result = await run_context_case(case, transport)

    assert result.passed is False
    assert result.invalid_state_transitions == ("execute:run-71", "preview:directory")
    premature = json.loads(result.transcript[19]["content"])
    assert premature["error_kind"] == "invalid_state_transition"


@pytest.mark.asyncio
async def test_native_stress_case_fails_without_observed_provider_compaction() -> None:
    case = CONTEXT_STRESS_CASES[0]
    transport = ExactTransport(
        case.expected_calls,
        case.expected_final,
        tool_name=case.tool.name,
        argument_name=case.tool.argument_name,
    )
    transport.name = "native_responses_websocket"

    result = await run_context_case(case, transport)

    assert result.task_exact is True
    assert result.native_compaction_required is True
    assert result.native_compaction_observed is False
    assert result.passed is False


@pytest.mark.asyncio
async def test_native_stress_case_passes_with_exact_task_and_compaction() -> None:
    case = CONTEXT_STRESS_CASES[0]
    transport = CompactingNativeTransport(
        case.expected_calls,
        case.expected_final,
        tool_name=case.tool.name,
        argument_name=case.tool.argument_name,
    )

    result = await run_context_case(case, transport)

    assert result.task_exact is True
    assert result.native_compaction_required is True
    assert result.native_compaction_observed is True
    assert result.passed is True


@pytest.mark.asyncio
async def test_codex_reference_prompt_contains_every_scripted_result(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured_prompt = ""

    class _Process:
        returncode = 0

        async def communicate(self) -> tuple[bytes, bytes]:
            expected = CONTEXT_EVAL_CASES[3].expected_final
            event = {
                "type": "item.completed",
                "item": {"type": "agent_message", "text": json.dumps(expected)},
            }
            return (json.dumps(event).encode() + b"\n", b"")

    async def fake_process(*command: str, **_kwargs: Any) -> _Process:
        nonlocal captured_prompt
        captured_prompt = command[-1]
        return _Process()

    monkeypatch.setattr("asyncio.create_subprocess_exec", fake_process)

    result = await run_codex_reference(
        CONTEXT_EVAL_CASES[3], model="gpt-test", reasoning_effort="medium"
    )

    assert result.passed is True
    assert '"retryable":true' in captured_prompt
    assert "upstream connection reset" in captured_prompt
    assert "second attempt succeeded" in captured_prompt


def test_summary_never_allows_efficiency_claim_when_quality_regresses() -> None:
    passing = _result_row("legacy_full_history_http", passed=True, case_id="safety")
    failing = _result_row("native_responses_websocket", passed=False, case_id="safety")
    failing["provider_compactions"] = [{"type": "compaction", "encrypted_content": "opaque"}]

    summary = summarize({"results": [passing, failing], "pricing": None})

    comparison = summary["comparison"]
    assert comparison["quality_gate_passed"] is False
    assert comparison["efficiency_interpretation_allowed"] is False
    assert summary["controlled_arms"]["native_responses_websocket"]["omission_runs"] == 1
    native = summary["controlled_arms"]["native_responses_websocket"]
    assert native["invalid_state_transition_runs"] == 0
    assert native["mean_estimated_input_cost_usd"] is None
    assert native["mean_estimated_output_cost_usd"] is None
    assert native["mean_estimated_total_cost_usd"] is None
    assert native["provider_compaction_runs"] == 1
    assert summary["by_case"]["safety"]["comparison"]["quality_gate_passed"] is False


def test_summary_calculates_cost_only_from_explicit_tariff() -> None:
    legacy = _result_row("legacy_full_history_http", passed=True)
    native = _result_row("native_responses_websocket", passed=True)
    pricing = {
        "input_per_1m": 2.0,
        "cached_input_per_1m": 0.5,
        "output_per_1m": 10.0,
    }

    summary = summarize({"results": [legacy, native], "pricing": pricing})

    # 8 fresh input * $2/M + 2 cached * $0.50/M + 3 output * $10/M.
    legacy_summary = summary["controlled_arms"]["legacy_full_history_http"]
    assert legacy_summary["mean_estimated_input_cost_usd"] == pytest.approx(0.000017)
    assert legacy_summary["mean_estimated_output_cost_usd"] == pytest.approx(0.000030)
    assert legacy_summary["mean_estimated_total_cost_usd"] == pytest.approx(0.000047)
    assert summary["comparison"]["native_estimated_cost_change_ratio"] == 0.0


def test_summary_preserves_case_level_differences() -> None:
    rows = [
        _result_row("legacy_full_history_http", passed=True, case_id="long", input_tokens=100),
        _result_row("native_responses_websocket", passed=True, case_id="long", input_tokens=80),
        _result_row("legacy_full_history_http", passed=True, case_id="short", input_tokens=10),
        _result_row("native_responses_websocket", passed=True, case_id="short", input_tokens=20),
    ]

    summary = summarize({"results": rows, "pricing": None})

    assert summary["by_case"]["long"]["comparison"][
        "native_logical_input_change_ratio"
    ] == pytest.approx(-0.2)
    assert summary["by_case"]["short"]["comparison"][
        "native_logical_input_change_ratio"
    ] == pytest.approx(1.0)
    assert summary["comparison"]["native_logical_input_change_ratio"] == pytest.approx(-1 / 11)


def test_pricing_requires_a_complete_nonnegative_tariff() -> None:
    with pytest.raises(ValueError, match="all three"):
        _pricing_from_args(
            Namespace(
                input_price_per_1m=1.0,
                cached_input_price_per_1m=None,
                output_price_per_1m=2.0,
            )
        )
    for bad_rate in (-0.1, float("nan"), float("inf")):
        with pytest.raises(ValueError, match="finite and nonnegative"):
            _pricing_from_args(
                Namespace(
                    input_price_per_1m=1.0,
                    cached_input_price_per_1m=bad_rate,
                    output_price_per_1m=2.0,
                )
            )


@pytest.mark.parametrize("run_id", ["../escape", "nested/path", "bad run", "", ".", ".."])
def test_run_id_cannot_escape_benchmark_output_directory(run_id: str) -> None:
    with pytest.raises(ValueError, match="safe path component"):
        _validate_run_id(run_id)


def _result_row(
    transport: str,
    *,
    passed: bool,
    case_id: str = "case",
    input_tokens: int = 10,
) -> dict[str, Any]:
    return {
        "case_id": case_id,
        "transport": transport,
        "passed": passed,
        "elapsed_seconds": 1.0,
        "outbound_bytes": 100,
        "usage": {
            "input_tokens": input_tokens,
            "cached_input_tokens": 2,
            "output_tokens": 3,
            "reasoning_output_tokens": 1,
        },
        "duplicate_calls": [],
        "provider_duplicate_calls": [],
        "provider_compactions": [],
        "coalesced_duplicate_calls": [],
        "missing_calls": [] if passed else ["missing"],
        "unexpected_calls": [],
        "invalid_state_transitions": [],
        "native_compaction_required": False,
        "native_compaction_observed": False,
        "used_previous_response_turns": 1 if "native" in transport else 0,
        "full_context_turns": 1,
        "effective_compact_threshold": 200_000 if "native" in transport else None,
    }
