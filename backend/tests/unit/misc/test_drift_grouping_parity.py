"""The Setup count groups drift exactly as the Checks screen does.

Both stacks read ``driftGroups.cases.json``: ``driftGroups.test.ts`` runs it
through ``groupDrift`` and this test through ``unapproved_changes``.
"""

from __future__ import annotations

import json

import pytest

from backend.modules.permissions.view_as.check_attention import unapproved_changes
from backend.tests.unit.misc._frontend_parity_helpers import REPO_ROOT

CASES = json.loads(
    (REPO_ROOT / "frontend/src/modules/viewAs/driftGroups.cases.json").read_text()
)["cases"]


@pytest.mark.parametrize("case", CASES, ids=[case["name"] for case in CASES])
def test_setup_counts_changes_as_the_checks_screen_groups_them(case):
    assert unapproved_changes(case["drift"]) == case["changes"]


def test_a_missing_drift_list_is_no_change():
    assert unapproved_changes(None) == 0
