"""Run quality-first Lodge context transport comparisons against live Codex.

The legacy and native arms use the same model, cases, prompts, tools, and
results. The optional Codex CLI arm is a separately labeled capability
reference because its production harness and accounting are not controlled.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import random
import re
import subprocess
import time
import uuid
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from backend.core.agent.evals.context_benchmark import create_transport, run_context_case
from backend.core.agent.evals.context_cases import (
    CONTEXT_EVAL_CASES,
    CONTEXT_STRESS_CASES,
    ContextEvalCase,
    case_manifest,
)
from backend.core.agent.evals.context_realistic_cases import CONTEXT_REALISTIC_CASES

DEFAULT_OUTPUT_ROOT = Path(".tmp/agent-context-benchmark")


@dataclass(frozen=True)
class Pricing:
    input_per_1m: float
    cached_input_per_1m: float
    output_per_1m: float

    def artifact(self) -> dict[str, Any]:
        return {
            "currency": "USD",
            "input_per_1m": self.input_per_1m,
            "cached_input_per_1m": self.cached_input_per_1m,
            "output_per_1m": self.output_per_1m,
            "source": "operator_supplied_cli",
        }


@dataclass(frozen=True)
class CodexReferenceResult:
    case_id: str
    model: str
    reasoning_effort: str
    passed: bool
    elapsed_seconds: float
    final_text: str
    actual_final: dict[str, Any] | None
    usage: dict[str, int]
    thread_id: str | None
    label: str = "codex_cli_reference_not_controlled_ab"


async def run_benchmark(args: argparse.Namespace) -> dict[str, Any]:
    selected_cases = _select_cases(args.case)
    run_id = args.run_id or datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    _validate_run_id(run_id)
    rng = random.Random(args.seed)
    results: list[dict[str, Any]] = []
    references: list[dict[str, Any]] = []
    pricing = _pricing_from_args(args)

    for replicate in range(1, args.replicates + 1):
        for case in selected_cases:
            order = ["legacy", "native"] if args.transport == "both" else [args.transport]
            if args.transport == "both":
                rng.shuffle(order)
            for transport_name in order:
                transport = create_transport(
                    transport=transport_name,
                    model=args.model,
                    instructions=case.instructions,
                    prompt_cache_key=f"agent-context-eval-{run_id}-{case.case_id}-{replicate}",
                    compact_threshold=args.compact_threshold,
                )
                result = await run_context_case(
                    case,
                    transport,
                    max_output_tokens=args.max_output_tokens,
                )
                results.append(
                    {
                        "replicate": replicate,
                        "pair_order": tuple(order),
                        **result.artifact(),
                    }
                )

    if args.codex_reference:
        for case in selected_cases:
            reference = await run_codex_reference(
                case,
                model=args.model,
                reasoning_effort=args.reasoning_effort,
            )
            references.append(asdict(reference))

    report = {
        "schema": "lodge.agent_context_benchmark.v1",
        "run_id": run_id,
        "created_at": datetime.now(UTC).isoformat(),
        "git_revision": _git_revision(),
        "model": args.model,
        "controlled_reasoning_effort": "low",
        "codex_reference_reasoning_effort": args.reasoning_effort,
        "replicates": args.replicates,
        "transport_scope": args.transport,
        "seed": args.seed,
        "compact_threshold": args.compact_threshold,
        "max_output_tokens": args.max_output_tokens,
        "quality_policy": {
            "efficiency_claims_require_all_controlled_runs_to_pass": True,
            "no_truncation_or_capability_reduction": True,
            "codex_reference_is_not_a_controlled_transport_arm": True,
            "comparison_scope": "end_to_end_implementation_arms",
            "transport_only_causality_claims_allowed": False,
        },
        "pricing": pricing.artifact() if pricing is not None else None,
        "cost_unavailable_reason": (
            None
            if pricing is not None
            else "No operator-supplied tariff; token counts do not establish monetary cost."
        ),
        "cases": case_manifest(selected_cases),
        "results": results,
        "codex_references": references,
    }
    report["summary"] = summarize(report)
    return report


def summarize(report: dict[str, Any]) -> dict[str, Any]:
    results = report["results"]
    pricing = report.get("pricing")
    overall = _summarize_results(results, pricing)
    case_ids = tuple(dict.fromkeys(str(row["case_id"]) for row in results))
    overall["by_case"] = {
        case_id: _summarize_results([row for row in results if row["case_id"] == case_id], pricing)
        for case_id in case_ids
    }
    return overall


def _summarize_results(
    results: list[dict[str, Any]], pricing: dict[str, Any] | None
) -> dict[str, Any]:
    arms: dict[str, dict[str, Any]] = {}
    for transport in ("legacy_full_history_http", "native_responses_websocket"):
        rows = [row for row in results if row["transport"] == transport]
        usage = [row["usage"] for row in rows]
        costs = [_cost_components(row["usage"], pricing) for row in rows]
        arms[transport] = {
            "runs": len(rows),
            "passed": sum(bool(row["passed"]) for row in rows),
            "pass_rate": _ratio(sum(bool(row["passed"]) for row in rows), len(rows)),
            "mean_elapsed_seconds": _mean(row["elapsed_seconds"] for row in rows),
            "mean_outbound_bytes": _mean(row["outbound_bytes"] for row in rows),
            "mean_input_tokens": _mean(row["input_tokens"] for row in usage),
            "mean_cached_input_tokens": _mean(row["cached_input_tokens"] for row in usage),
            "mean_uncached_input_tokens": _mean(
                row["input_tokens"] - row["cached_input_tokens"] for row in usage
            ),
            "mean_output_tokens": _mean(row["output_tokens"] for row in usage),
            "mean_reasoning_output_tokens": _mean(row["reasoning_output_tokens"] for row in usage),
            "mean_estimated_input_cost_usd": _mean_cost(costs, "input_usd"),
            "mean_estimated_output_cost_usd": _mean_cost(costs, "output_usd"),
            "mean_estimated_total_cost_usd": _mean_cost(costs, "total_usd"),
            "duplicate_call_runs": sum(bool(row["duplicate_calls"]) for row in rows),
            "provider_duplicate_call_runs": sum(
                bool(row["provider_duplicate_calls"]) for row in rows
            ),
            "provider_compaction_runs": sum(bool(row["provider_compactions"]) for row in rows),
            "native_compaction_requirement_failures": sum(
                bool(row["native_compaction_required"])
                and not bool(row["native_compaction_observed"])
                for row in rows
            ),
            "coalesced_duplicate_call_runs": sum(
                bool(row["coalesced_duplicate_calls"]) for row in rows
            ),
            "omission_runs": sum(bool(row["missing_calls"]) for row in rows),
            "unexpected_call_runs": sum(bool(row["unexpected_calls"]) for row in rows),
            "invalid_state_transition_runs": sum(
                bool(row.get("invalid_state_transitions")) for row in rows
            ),
            "previous_response_turns": sum(row["used_previous_response_turns"] for row in rows),
            "full_context_turns": sum(row["full_context_turns"] for row in rows),
        }

    all_controlled_pass = all(bool(row["passed"]) for row in results)
    legacy = arms["legacy_full_history_http"]
    native = arms["native_responses_websocket"]
    comparison = {
        "quality_gate_passed": all_controlled_pass,
        "native_outbound_bytes_change_ratio": _change(
            native["mean_outbound_bytes"], legacy["mean_outbound_bytes"]
        ),
        "native_logical_input_change_ratio": _change(
            native["mean_input_tokens"], legacy["mean_input_tokens"]
        ),
        "native_uncached_input_change_ratio": _change(
            native["mean_uncached_input_tokens"], legacy["mean_uncached_input_tokens"]
        ),
        "native_latency_change_ratio": _change(
            native["mean_elapsed_seconds"], legacy["mean_elapsed_seconds"]
        ),
        "native_estimated_cost_change_ratio": _change(
            native["mean_estimated_total_cost_usd"],
            legacy["mean_estimated_total_cost_usd"],
        ),
        "efficiency_interpretation_allowed": all_controlled_pass,
    }
    return {"controlled_arms": arms, "comparison": comparison}


async def run_codex_reference(
    case: ContextEvalCase,
    *,
    model: str,
    reasoning_effort: str,
) -> CodexReferenceResult:
    prompt = (
        "Solve this fixed capability reference. Return only compact JSON.\n\n"
        f"Instructions:\n{case.instructions}\n\n"
        f"User request:\n{case.user_prompt}\n\n"
        "All tool results are provided inline because this is a separately labeled Codex "
        "reference, not a controlled transport comparison. default_results contains the "
        "ordinary result for each argument. scripted_results contains chronological results "
        "for repeated calls and takes precedence when present:\n"
        + json.dumps(
            {
                "default_results": case.results,
                "scripted_results": case.scripted_results,
            },
            sort_keys=True,
            separators=(",", ":"),
        )
    )
    command = [
        "codex",
        "exec",
        "--ephemeral",
        "--json",
        "--ignore-user-config",
        "--ignore-rules",
        "--skip-git-repo-check",
        "--sandbox",
        "read-only",
        "-C",
        "/tmp",
        "-m",
        model,
        "-c",
        f'model_reasoning_effort="{reasoning_effort}"',
        prompt,
    ]
    started = time.perf_counter()
    process = await asyncio.create_subprocess_exec(
        *command,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    stdout, stderr = await process.communicate()
    if process.returncode != 0:
        raise RuntimeError(
            f"Codex reference failed ({process.returncode}): "
            f"{stderr.decode(errors='replace')[:1_000]}"
        )
    final_text = ""
    usage: dict[str, int] = {}
    thread_id: str | None = None
    for raw_line in stdout.decode().splitlines():
        try:
            event = json.loads(raw_line)
        except json.JSONDecodeError:
            continue
        if event.get("type") == "thread.started":
            thread_id = str(event.get("thread_id") or "") or None
        if event.get("type") == "item.completed":
            item = event.get("item")
            if isinstance(item, dict) and item.get("type") == "agent_message":
                final_text = str(item.get("text") or "")
        if event.get("type") == "turn.completed" and isinstance(event.get("usage"), dict):
            usage = {key: int(value or 0) for key, value in event["usage"].items()}
    actual = _parse_json_object(final_text)
    return CodexReferenceResult(
        case_id=case.case_id,
        model=model,
        reasoning_effort=reasoning_effort,
        passed=actual == case.expected_final,
        elapsed_seconds=time.perf_counter() - started,
        final_text=final_text,
        actual_final=actual,
        usage=usage,
        thread_id=thread_id,
    )


def write_report(report: dict[str, Any], output_root: Path) -> Path:
    destination = output_root / str(report["run_id"])
    destination.mkdir(parents=True, exist_ok=False)
    report_path = destination / "report.json"
    temp_path = destination / f"report.{uuid.uuid4().hex}.tmp"
    temp_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    temp_path.replace(report_path)
    return report_path


def _select_cases(case_ids: list[str]) -> tuple[ContextEvalCase, ...]:
    if not case_ids:
        return CONTEXT_EVAL_CASES
    available = CONTEXT_EVAL_CASES + CONTEXT_REALISTIC_CASES + CONTEXT_STRESS_CASES
    indexed = {case.case_id: case for case in available}
    unknown = sorted(set(case_ids) - indexed.keys())
    if unknown:
        raise ValueError(f"unknown context eval cases: {', '.join(unknown)}")
    return tuple(indexed[case_id] for case_id in case_ids)


def _validate_run_id(run_id: str) -> None:
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}", run_id) or run_id in {".", ".."}:
        raise ValueError(
            "run id must be one safe path component using letters, numbers, '.', '_', or '-'"
        )


def _git_revision() -> str:
    return subprocess.run(
        ["git", "rev-parse", "HEAD"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def _parse_json_object(text: str) -> dict[str, Any] | None:
    stripped = text.strip()
    if stripped.startswith("```json") and stripped.endswith("```"):
        stripped = stripped[7:-3].strip()
    try:
        value = json.loads(stripped)
    except json.JSONDecodeError:
        return None
    return value if isinstance(value, dict) else None


def _mean(values: Any) -> float | None:
    rows = tuple(values)
    return sum(rows) / len(rows) if rows else None


def _ratio(numerator: int, denominator: int) -> float | None:
    return numerator / denominator if denominator else None


def _change(current: float | None, baseline: float | None) -> float | None:
    if current is None or baseline in {None, 0}:
        return None
    return current / baseline - 1


def _cost_components(usage: dict[str, Any], pricing: Any) -> dict[str, float] | None:
    if not isinstance(pricing, dict):
        return None
    total_input = max(int(usage.get("input_tokens") or 0), 0)
    cached_input = min(max(int(usage.get("cached_input_tokens") or 0), 0), total_input)
    fresh_input = total_input - cached_input
    output = max(int(usage.get("output_tokens") or 0), 0)
    input_usd = (
        fresh_input * float(pricing["input_per_1m"])
        + cached_input * float(pricing["cached_input_per_1m"])
    ) / 1_000_000
    output_usd = output * float(pricing["output_per_1m"]) / 1_000_000
    return {
        "input_usd": input_usd,
        "output_usd": output_usd,
        "total_usd": input_usd + output_usd,
    }


def _mean_cost(costs: list[dict[str, float] | None], key: str) -> float | None:
    available = [cost[key] for cost in costs if cost is not None]
    return _mean(available)


def _pricing_from_args(args: argparse.Namespace) -> Pricing | None:
    values = (
        args.input_price_per_1m,
        args.cached_input_price_per_1m,
        args.output_price_per_1m,
    )
    if all(value is None for value in values):
        return None
    if any(value is None for value in values):
        raise ValueError("all three pricing arguments are required when estimating cost")
    if any(not math.isfinite(value) or value < 0 for value in values):
        raise ValueError("pricing arguments must be finite and nonnegative")
    return Pricing(*values)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", default="gpt-5.6-sol")
    parser.add_argument("--reasoning-effort", default="medium")
    parser.add_argument("--replicates", type=int, default=3)
    parser.add_argument("--seed", type=int, default=17)
    parser.add_argument("--compact-threshold", type=int, default=360_000)
    parser.add_argument("--transport", choices=("both", "legacy", "native"), default="both")
    parser.add_argument("--max-output-tokens", type=int, default=4_000)
    parser.add_argument("--case", action="append", default=[])
    parser.add_argument("--codex-reference", action="store_true")
    parser.add_argument("--run-id", default="")
    parser.add_argument("--output-root", type=Path, default=DEFAULT_OUTPUT_ROOT)
    parser.add_argument("--input-price-per-1m", type=float)
    parser.add_argument("--cached-input-price-per-1m", type=float)
    parser.add_argument("--output-price-per-1m", type=float)
    return parser.parse_args(argv)


async def async_main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.replicates < 1:
        raise ValueError("replicates must be at least 1")
    report = await run_benchmark(args)
    report_path = write_report(report, args.output_root)
    print(json.dumps(report["summary"], indent=2, sort_keys=True))
    print(f"Wrote complete benchmark artifact: {report_path}")
    return 0 if report["summary"]["comparison"]["quality_gate_passed"] else 1


def main() -> int:
    return asyncio.run(async_main())


if __name__ == "__main__":
    raise SystemExit(main())
