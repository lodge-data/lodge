"""Frontend drift guards for ontology admin endpoints."""

from __future__ import annotations

from pathlib import Path

import pytest

pytestmark = pytest.mark.contract

REPO_ROOT = Path(__file__).resolve().parents[4]
FRONTEND_SRC = REPO_ROOT / "frontend" / "src"

REMOVED_ENTITY_RESOLUTION_ENDPOINTS = (
    "/admin/entity-resolution-rules",
    "/admin/entity-resolution-policies",
)


def test_frontend_does_not_call_removed_entity_resolution_endpoints() -> None:
    offenders: list[str] = []
    for path in sorted(FRONTEND_SRC.rglob("*")):
        if path.suffix not in {".ts", ".tsx"}:
            continue
        text = path.read_text()
        for endpoint in REMOVED_ENTITY_RESOLUTION_ENDPOINTS:
            if endpoint in text:
                offenders.append(f"{path.relative_to(REPO_ROOT)} uses {endpoint}")

    assert not offenders, (
        "Frontend code must use the contract-backed entity-resolution API. "
        "These legacy endpoints were removed by migration 0224:\n"
        + "\n".join(offenders)
    )
