"""Regression coverage for the project-branch cutover migration."""

from __future__ import annotations

from pathlib import Path

import pytest

pytestmark = pytest.mark.unit


def test_legacy_checks_are_dropped_before_values_are_rewritten() -> None:
    source = (
        Path(__file__).resolve().parents[3]
        / "migrations"
        / "versions"
        / "0398_unify_project_branch_runtime.py"
    ).read_text(encoding="utf-8")

    action_drop = source.index('"ck_project_branch_merge_run_action"')
    action_rewrite = source.index("SET action = 'delete'")
    status_drop = source.index('"ck_simulation_environment_status"')
    discarded_rewrite = source.index("SET status = 'deleted'")
    discarding_rewrite = source.index("SET status = 'deleting'")

    assert action_drop < action_rewrite
    assert status_drop < discarded_rewrite
    assert status_drop < discarding_rewrite
