"""Identity-resolution gates for the ontology E2E scale harness."""

from __future__ import annotations

from typing import Any


def identity_accuracy_failures(identity_audit: dict[str, Any] | None) -> list[str]:
    if identity_audit is None:
        return []
    failures: list[str] = []
    if identity_audit.get("gate_status") != "pass":
        failures.append("identity resolution accuracy gate failed")
    for finding in identity_audit.get("findings", []):
        if finding.get("severity") == "error":
            failures.append(f"identity resolution accuracy error: {finding.get('message')}")
    return failures


__all__ = ["identity_accuracy_failures"]
