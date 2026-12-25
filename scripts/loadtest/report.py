"""Render stepped-concurrency results as text, Markdown and JSON."""

from __future__ import annotations

import json
from collections import defaultdict
from typing import Any

from .engine import StepResult
from .stats import percentile, summarize, summarize_by_endpoint


def step_report(result: StepResult) -> dict[str, Any]:
    flows: dict[str, list[float]] = defaultdict(list)
    failed_flows: dict[str, int] = defaultdict(int)
    for flow in result.flows:
        flows[flow.flow].append(flow.duration_s * 1000)
        if not flow.ok:
            failed_flows[flow.flow] += 1
    return {
        "vus": result.vus,
        "wall_s": result.wall_s,
        "overall": summarize(result.samples, result.wall_s),
        "endpoints": summarize_by_endpoint(result.samples, result.wall_s),
        "flows": {
            name: {
                "count": len(durations),
                "failed": failed_flows[name],
                "p50_ms": percentile(sorted(durations), 0.50),
                "p95_ms": percentile(sorted(durations), 0.95),
            }
            for name, durations in sorted(flows.items())
        },
    }


def build_report(
    scenario_name: str, base_url: str, settings: dict[str, Any], steps: list[StepResult]
) -> dict[str, Any]:
    return {
        "scenario": scenario_name,
        "base_url": base_url,
        "settings": settings,
        "steps": [step_report(step) for step in steps],
    }


def _ms(value: float) -> str:
    return f"{value:,.0f}"


def render_text(report: dict[str, Any]) -> str:
    lines = [
        f"scenario {report['scenario']}  target {report['base_url']}",
        f"settings {json.dumps(report['settings'], sort_keys=True)}",
    ]
    lines.append("")
    lines.append(
        f"{'vus':>4} {'req':>7} {'rps':>7} {'ok rps':>7} {'err %':>6} "
        f"{'p50 ms':>8} {'p95 ms':>8} {'p99 ms':>8}"
    )
    for step in report["steps"]:
        o = step["overall"]
        lines.append(
            f"{step['vus']:>4} {o['requests']:>7} {o['throughput_rps']:>7.1f} "
            f"{o['ok_throughput_rps']:>7.1f} {o['error_rate'] * 100:>6.1f} "
            f"{_ms(o['p50_ms']):>8} {_ms(o['p95_ms']):>8} {_ms(o['p99_ms']):>8}"
        )
    for step in report["steps"]:
        lines.append("")
        lines.append(f"== {step['vus']} virtual users, {step['wall_s']:.0f}s")
        lines.append(
            f"{'endpoint':<34} {'req':>6} {'rps':>6} {'err %':>6} "
            f"{'p50':>7} {'p95':>7} {'p99':>7}  (ms; latency of successful requests)"
        )
        for name, e in step["endpoints"].items():
            lines.append(
                f"{name:<34} {e['requests']:>6} {e['throughput_rps']:>6.1f} "
                f"{e['error_rate'] * 100:>6.1f} {_ms(e['p50_ms']):>7} "
                f"{_ms(e['p95_ms']):>7} {_ms(e['p99_ms']):>7}"
            )
        for name, flow in step["flows"].items():
            lines.append(
                f"  journey {name:<24} {flow['count']:>5} runs, {flow['failed']} with a failure, "
                f"p50 {_ms(flow['p50_ms'])} ms, p95 {_ms(flow['p95_ms'])} ms"
            )
        failures = step["overall"]["failures"]
        for key, count in failures.items():
            lines.append(f"  failure x{count}: {key}")
    return "\n".join(lines)


def render_markdown(report: dict[str, Any]) -> str:
    out = [f"# Load test: {report['scenario']}", "", f"Target `{report['base_url']}`", ""]
    out.append("| VUs | requests | rps | ok rps | error % | p50 ms | p95 ms | p99 ms |")
    out.append("| --- | --- | --- | --- | --- | --- | --- | --- |")
    for step in report["steps"]:
        o = step["overall"]
        out.append(
            f"| {step['vus']} | {o['requests']} | {o['throughput_rps']:.1f} | "
            f"{o['ok_throughput_rps']:.1f} | {o['error_rate'] * 100:.1f} | "
            f"{_ms(o['p50_ms'])} | {_ms(o['p95_ms'])} | {_ms(o['p99_ms'])} |"
        )
    for step in report["steps"]:
        out += ["", f"## {step['vus']} virtual users", ""]
        out.append("| endpoint | requests | rps | error % | p50 ms | p95 ms | p99 ms |")
        out.append("| --- | --- | --- | --- | --- | --- | --- |")
        for name, e in step["endpoints"].items():
            out.append(
                f"| {name} | {e['requests']} | {e['throughput_rps']:.1f} | "
                f"{e['error_rate'] * 100:.1f} | {_ms(e['p50_ms'])} | {_ms(e['p95_ms'])} | "
                f"{_ms(e['p99_ms'])} |"
            )
        failures = step["overall"]["failures"]
        if failures:
            out += ["", "Failures:", ""]
            out += [f"- {count} x `{key}`" for key, count in failures.items()]
    return "\n".join(out) + "\n"
