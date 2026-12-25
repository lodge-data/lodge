"""Fail on high npm advisories except reviewed, inapplicable execution paths."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

SEVERITY = {"low": 1, "moderate": 2, "high": 3, "critical": 4}


def _ignored_advisories(path: Path) -> dict[str, str]:
    ignored: dict[str, str] = {}
    for number, raw_line in enumerate(path.read_text().splitlines(), start=1):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        advisory, separator, rationale = line.partition("#")
        advisory = advisory.strip()
        rationale = rationale.strip()
        if not separator or len(rationale) < 20:
            raise ValueError(f"{path}:{number}: advisory exceptions require a concrete rationale")
        if not advisory.startswith("GHSA-"):
            raise ValueError(f"{path}:{number}: expected an exact GHSA advisory ID")
        ignored[advisory] = rationale
    return ignored


def _advisory_id(via: dict[str, Any]) -> str:
    url = str(via.get("url") or "")
    return url.rstrip("/").rsplit("/", 1)[-1]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--ignore", type=Path, required=True)
    parser.add_argument("--severity", choices=tuple(SEVERITY), default="high")
    args = parser.parse_args()

    report = json.loads(args.report.read_text())
    ignored = _ignored_advisories(args.ignore)
    vulnerabilities = report.get("vulnerabilities") or {}
    observed_ignored: set[str] = set()
    unresolved: dict[str, list[str]] = {}
    memo: dict[str, bool] = {}

    def is_resolved(name: str, stack: set[str]) -> bool:
        if name in memo:
            return memo[name]
        if name in stack:
            return False
        vulnerability = vulnerabilities.get(name)
        if not isinstance(vulnerability, dict):
            return True
        if SEVERITY.get(str(vulnerability.get("severity")), 0) < SEVERITY[args.severity]:
            return True
        reasons: list[str] = []
        resolved = True
        for via in vulnerability.get("via") or []:
            if isinstance(via, str):
                if not is_resolved(via, stack | {name}):
                    resolved = False
                    reasons.append(f"through {via}")
                continue
            if not isinstance(via, dict):
                resolved = False
                reasons.append("unknown advisory")
                continue
            advisory = _advisory_id(via)
            if advisory in ignored:
                observed_ignored.add(advisory)
                continue
            resolved = False
            reasons.append(f"{advisory}: {via.get('title') or 'unnamed advisory'}")
        memo[name] = resolved
        if not resolved:
            unresolved[name] = reasons
        return resolved

    for package in vulnerabilities:
        is_resolved(package, set())

    stale = set(ignored) - observed_ignored
    if stale:
        for advisory in sorted(stale):
            print(f"stale npm audit exception: {advisory}")
        return 1
    if unresolved:
        for package, reasons in sorted(unresolved.items()):
            print(f"{package}: {'; '.join(reasons) or 'unresolved vulnerability'}")
        return 1
    for advisory in sorted(observed_ignored):
        print(f"reviewed inapplicable advisory: {advisory} — {ignored[advisory]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
