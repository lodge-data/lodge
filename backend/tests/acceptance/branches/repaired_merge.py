"""Merge as a merge did before it carried history to Main, then repair the member.

``MERGE_PATHS`` parametrizes a sacred test over a fresh merge and this path.
Both must leave Main reading what the branch read: the repair
(``backend/scripts/repairs/repair_merged_branch_history.py``) must give a member
merged before the history promotions existed exactly what a merge gives now.

The old merge is the current one with its two whole-branch history steps
(``promote_resolution_history`` and ``promote_annotations``) switched off,
which is what a merge before them did. Before the repair, compaction's purge
guard must refuse the member; a dry run must write nothing and predict what the
guard measured; the repair, in one-row batches, must leave nothing for the
guard; and a second repair must promote nothing.
"""

from __future__ import annotations

import io
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.modules.project_branches import merge_layered
from backend.modules.project_branches.merged_history import (
    UnpromotedHistory,
    labelled_counts,
    pending_promotions,
    require_promoted,
)
from backend.scripts.repairs import repair_merged_branch_history as repair
from backend.tests.acceptance.branches import scenario as fixture_scenario
from backend.tests.support.branch_worker import operator_role

MERGE = "merge"
REPAIRED = "merge_before_history_then_repair"
MERGE_PATHS = (MERGE, REPAIRED)


def merge_via(
    path: str,
    client: TestClient,
    session: Session,
    scenario: fixture_scenario.Scenario,
    monkeypatch: pytest.MonkeyPatch,
) -> dict[str, Any] | None:
    """Merge the scenario by ``path``; for ``REPAIRED`` the repair's final summary."""

    if path == MERGE:
        fixture_scenario.merge(client, session, scenario)
        return None
    with monkeypatch.context() as old_merge:
        old_merge.setattr(merge_layered, "promote_resolution_history", lambda *_a, **_k: {})
        old_merge.setattr(merge_layered, "promote_annotations", lambda *_a, **_k: {})
        fixture_scenario.merge(client, session, scenario)
    with operator_role(session):
        branch_id = scenario.branch.id
        left_behind = labelled_counts(session, branch_id)
        pending = pending_promotions(session, branch_id)
        assert pending, "the old merge left no history the current merge promotes"
        with pytest.raises(UnpromotedHistory, match="repair_merged_branch_history"):
            require_promoted(session, branch_id)
        session.rollback()

        dry = repair.run_repair(
            session, branch_id, batch_size=2_000, apply=False, out=io.StringIO()
        )
        assert labelled_counts(session, branch_id) == left_behind, "a dry run wrote"
        assert dry["pending"] == pending, (dry, pending)
        # A dry run's batches are each rolled back, so a table whose parent the
        # same repair promotes (a run's nodes) counts only what is Main already.
        assert all(count <= pending[table] for table, count in dry["promoted"].items()), dry
        applied = repair.run_repair(session, branch_id, batch_size=1, apply=True, out=io.StringIO())
        assert applied["promoted"] == pending
        assert applied["pending"] == {}
        again = repair.run_repair(session, branch_id, batch_size=1, apply=True, out=io.StringIO())
        assert again["promoted"] == {} and again["pending"] == {}
        session.expire_all()
        return applied


__all__ = ["MERGE", "MERGE_PATHS", "REPAIRED", "merge_via"]
