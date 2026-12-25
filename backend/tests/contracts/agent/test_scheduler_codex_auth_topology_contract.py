"""Deployment contract for scheduled Codex-backed agent work."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.contract


def _service_block(compose_text: str, service_name: str) -> str:
    marker = f"\n  {service_name}:\n"
    start = compose_text.index(marker) + len(marker)
    match = re.search(r"\n  [A-Za-z0-9_-]+:\n", compose_text[start:])
    if match is None:
        return compose_text[start:]
    return compose_text[start : start + match.start()]


@pytest.mark.parametrize("service_name", ["api", "worker", "scheduler"])
def test_agent_runtime_services_share_codex_auth_storage(service_name: str) -> None:
    compose = Path("docker-compose.yml").read_text()
    service = _service_block(compose, service_name)

    assert "documentdata:/app/data" in service


def test_scheduler_waits_for_agent_runtime_storage_initialization() -> None:
    compose = Path("docker-compose.yml").read_text()
    scheduler = _service_block(compose, "scheduler")

    assert "storage-init:" in scheduler
    assert "condition: service_completed_successfully" in scheduler
