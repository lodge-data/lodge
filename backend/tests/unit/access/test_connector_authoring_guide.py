"""Drift checks for the contributor connector authoring guide."""

from __future__ import annotations

from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

REPO_ROOT = Path(__file__).resolve().parents[4]
GUIDE_PATH = REPO_ROOT / "docs" / "connectors" / "authoring.md"
TEMPLATE_PATH = (
    REPO_ROOT / "backend" / "core" / "connectors" / "templates" / "minimal_http_connector.py"
)


def test_authoring_guide_covers_required_connector_contract_sections() -> None:
    text = GUIDE_PATH.read_text()
    required_headings = [
        "## Auth and Config",
        "## Sync Behavior",
        "## Downstream Writes",
        "## Incremental Updates",
        "## Purge Behavior",
        "## Secrets Handling",
        "## Tenant and Project Isolation",
        "## Local Testing",
    ]

    for heading in required_headings:
        assert heading in text


def test_authoring_guide_links_template_and_downstream_contracts() -> None:
    text = GUIDE_PATH.read_text()

    assert TEMPLATE_PATH.exists()
    assert "backend/core/connectors/templates/minimal_http_connector.py" in text
    assert "document.chunks.materialized" in text
    assert "dispatch_pipeline_triggers_for_connector_completion" in text
    assert "/api/connectors/{connector_id}/purge-data" in text
