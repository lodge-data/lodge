"""Stage all and unstage all write O(1) rows; selective staging O(selection).

Counted from ``pg_stat_xact_user_tables``: the rows this transaction updated in
the change ledger and in ``project_branches``. Before the stage-all watermark,
staging a 50,000-change branch updated 50,000 ledger rows.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import event, text
from sqlmodel import Session

from backend.core.db.owner_operations import analyze_table
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.modules.project_branches.branch_change_queries import (
    list_branch_changes,
    stage_changes,
    summarize_branch_changes,
)
from backend.modules.project_branches.stage_state import (
    load_stage_state,
    stage_all,
    staged_keys,
    unstage_all,
)

pytestmark = pytest.mark.integration

_CHANGES = 50_000
_COMMITTED = 49_000


def _updates(session: Session) -> dict[str, int]:
    rows = session.execute(
        text(
            "SELECT relname, n_tup_upd + n_tup_ins FROM pg_stat_xact_user_tables "
            "WHERE relname IN ('project_branch_changes', 'project_branches')"
        )
    ).all()
    return {name: int(count) for name, count in rows}


def _delta(session: Session, before: dict[str, int]) -> dict[str, int]:
    after = _updates(session)
    return {name: after.get(name, 0) - before.get(name, 0) for name in after}


def test_stage_all_on_a_50k_change_branch_touches_one_row(
    db_session: Session, project: Project
) -> None:
    branch = ProjectBranch(
        tenant_id=project.tenant_id, project_id=project.id, name=f"cost-{uuid.uuid4().hex[:6]}"
    )
    db_session.add(branch)
    db_session.flush()
    # 49,000 committed changes and 1,000 with an uncommitted version.
    db_session.execute(
        text(
            """
            INSERT INTO project_branch_changes
                (id, created_at, updated_at, tenant_id, project_id, branch_id, resource_kind,
                 resource_id, logical_resource_id, display_name, change_type, staged,
                 after_fingerprint, committed_fingerprint, details)
            SELECT gen_random_uuid(), now(), now(), :tenant, :project, :branch, 'entity',
                   id, id, 'change ' || n, 'created', false, md5(n::text),
                   CASE WHEN n <= :committed THEN md5(n::text) END, '{}'::jsonb
              FROM (SELECT n, gen_random_uuid() AS id FROM generate_series(1, :total) n) s
            """
        ),
        {
            "tenant": project.tenant_id,
            "project": project.id,
            "branch": branch.id,
            "total": _CHANGES,
            "committed": _COMMITTED,
        },
    )
    analyze_table(db_session, "project_branch_changes")
    pending = _CHANGES - _COMMITTED

    before = _updates(db_session)
    stage_all(db_session, branch)
    assert _delta(db_session, before) == {"project_branch_changes": 0, "project_branches": 1}
    summary = summarize_branch_changes(db_session, branch)["by_state"]
    assert summary == {"staged": pending, "committed": _COMMITTED}

    # A commit under the watermark seeks the uncommitted rows by index, never
    # the committed rest of the ledger.
    stage = load_stage_state(db_session, branch.id)
    assert len(staged_keys(db_session, branch, stage, limit=_CHANGES)) == pending
    captured: list[str] = []

    def capture(_conn, cursor, statement, parameters, _context, _many):
        if "UNION ALL" in statement:
            captured.append(cursor.mogrify(statement, parameters).decode())

    bind = db_session.get_bind()
    event.listen(bind, "before_cursor_execute", capture)
    try:
        staged_keys(db_session, branch, stage, limit=1000)
    finally:
        event.remove(bind, "before_cursor_execute", capture)
    plan = "\n".join(db_session.connection().exec_driver_sql(f"EXPLAIN {captured[0]}").scalars())
    assert "ix_project_branch_changes_unsettled" in plan, plan
    assert "Seq Scan" not in plan, plan

    before = _updates(db_session)
    unstage_all(db_session, branch)
    assert _delta(db_session, before) == {"project_branch_changes": 0, "project_branches": 1}
    assert summarize_branch_changes(db_session, branch)["by_state"].get("staged") is None

    # Selective staging writes the rows it flips, and unstage all clears only them.
    selection = list_branch_changes(db_session, branch, states=["untracked"], limit=10)
    before = _updates(db_session)
    applied, _ = stage_changes(
        db_session, branch=branch, changes=selection, staged=True, actor_id=None
    )
    assert len(applied) == 10
    assert _delta(db_session, before)["project_branch_changes"] == 10
    before = _updates(db_session)
    unstage_all(db_session, branch)
    assert _delta(db_session, before) == {"project_branch_changes": 10, "project_branches": 1}
