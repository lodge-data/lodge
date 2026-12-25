"""Agent parity with git for the checked-out project branch.

Two regressions live here. The agent could stage and commit but never merge,
because requesting a merge updates the branch row and ``project_branches`` is
Main-only control plane; and the change ledger came back as one unbounded list
that the LLM history bound cut mid-array, so a branch with more changes than
fit in a tool result could not be fully staged.
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone

import pytest
from sqlmodel import Session, select

from backend.core.agent.project_branch_tool import ProjectBranchTool
from backend.core.auth.base import AuthUser
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_scope import (
    BranchScopeViolation,
    selected_branch_scope,
)
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity
from backend.models.project_branches import (
    ProjectBranch,
    ProjectBranchChange,
    ProjectBranchMergeRun,
)
from backend.models.projects.projects import Project
from backend.modules.project_branches.copy_on_write import ensure_working_copy

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _project_tenant(project: Project):
    """The agent reads in its project's tenant, as it does in production.

    Ledger rows here name resources that were never written. Only a caller
    cleared for the whole project sees such a change; anyone judged record by
    record would find nothing to open and see it as hidden.
    """
    with tenant_scope(project.tenant_id):
        yield


def _branch(db_session: Session, project: Project, name: str) -> ProjectBranch:
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=name,
        clock_at=datetime.now(timezone.utc),
    )
    db_session.add(branch)
    db_session.commit()
    db_session.refresh(branch)
    return branch


def _changes(
    db_session: Session,
    project: Project,
    branch: ProjectBranch,
    *,
    count: int,
    kind: str = "entity",
    prefix: str = "Wisconsin prospect",
) -> list[ProjectBranchChange]:
    created: list[ProjectBranchChange] = []
    for index in range(count):
        change = ProjectBranchChange(
            tenant_id=project.tenant_id,
            project_id=project.id,
            branch_id=branch.id,
            resource_kind=kind,
            resource_id=(resource_id := uuid.uuid4()),
            logical_resource_id=resource_id,
            display_name=f"{prefix} {index:03d}",
            change_type="created",
            after_fingerprint=f"fingerprint-{kind}-{index}",
            summary="a" * 400,
        )
        db_session.add(change)
        created.append(change)
    db_session.commit()
    return created


def _tool(session_factory, project: Project, user: User) -> ProjectBranchTool:
    return ProjectBranchTool(
        session_factory,
        project_id=project.id,
        user_id=user.id,
        auth_user=AuthUser(
            user_id=str(user.id),
            email=user.email,
            display_name=user.display_name,
            is_admin=True,
            tenant_id=project.tenant_id,
        ),
    )


@pytest.mark.asyncio
async def test_merge_can_be_requested_from_inside_the_checked_out_branch(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    branch = _branch(db_session, project, "wisconsin-prospecting")
    _changes(db_session, project, branch, count=3)
    sent: list[str] = []
    monkeypatch.setattr(
        "backend.workers.project_branches.run_project_branch_actor.send",
        lambda run_id: sent.append(run_id),
    )
    tool = _tool(session_factory, project, admin_user)

    with selected_branch_scope(branch.id):
        staged = await tool.execute({"action": "set_staged", "staged": True, "all_matching": True})
        assert staged["ok"] is True
        committed = await tool.execute({"action": "commit", "message": "prospecting workflow"})
        assert committed["ok"] is True
        merged = await tool.execute({"action": "merge"})

    assert merged["ok"] is True, merged.get("error")
    assert merged["merge_run_id"]
    assert sent == [merged["merge_run_id"]]
    run = db_session.get(ProjectBranchMergeRun, uuid.UUID(merged["merge_run_id"]))
    assert run is not None and run.action == "merge"
    db_session.refresh(branch)
    assert branch.status == "merging"


def test_a_branch_still_cannot_mutate_another_branch_row(
    db_session: Session,
    project: Project,
) -> None:
    mine = _branch(db_session, project, "mine")
    theirs = _branch(db_session, project, "theirs")

    with selected_branch_scope(mine.id):
        theirs.status = "merging"
        db_session.add(theirs)
        with pytest.raises(BranchScopeViolation, match="Main-only project_branches"):
            db_session.flush()
    db_session.rollback()


def test_a_branch_cannot_rewrite_its_own_tenant_or_project(
    db_session: Session,
    project: Project,
) -> None:
    """The self-write exemption is lifecycle columns only, not the scope columns."""

    mine = _branch(db_session, project, "escalation")

    for column, value in (
        ("tenant_id", uuid.uuid4()),
        ("project_id", uuid.uuid4()),
        ("name", "renamed"),
    ):
        with selected_branch_scope(mine.id):
            setattr(mine, column, value)
            db_session.add(mine)
            with pytest.raises(BranchScopeViolation, match="may only update"):
                db_session.flush()
        db_session.rollback()


def test_a_branch_still_cannot_create_a_branch_row(
    db_session: Session,
    project: Project,
) -> None:
    mine = _branch(db_session, project, "mine-create")

    with selected_branch_scope(mine.id):
        db_session.add(
            ProjectBranch(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name="smuggled",
                clock_at=datetime.now(timezone.utc),
            )
        )
        with pytest.raises(BranchScopeViolation, match="Main-only project_branches"):
            db_session.flush()
    db_session.rollback()


def test_a_branch_still_cannot_delete_its_own_branch_row(
    db_session: Session,
    project: Project,
) -> None:
    mine = _branch(db_session, project, "mine-delete")

    with selected_branch_scope(mine.id):
        db_session.delete(mine)
        with pytest.raises(BranchScopeViolation, match="Main-only project_branches"):
            db_session.flush()
    db_session.rollback()


@pytest.mark.asyncio
async def test_inspect_pages_the_change_ledger_and_reports_what_is_unseen(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    branch = _branch(db_session, project, "paged")
    _changes(db_session, project, branch, count=56)
    tool = _tool(session_factory, project, admin_user)

    with selected_branch_scope(branch.id):
        first = await tool.execute({"action": "inspect"})
        assert first["change_page"]["total"] == 56
        assert first["change_page"]["next_offset"] is not None
        assert len(first["changes"]) == first["change_page"]["returned"] < 56
        assert first["change_summary"]["total"] == 56
        assert first["change_summary"]["by_state"] == {"untracked": 56}
        assert first["change_summary"]["by_kind"] == {"entity": 56}

        seen: list[str] = [change["id"] for change in first["changes"]]
        page = first
        while page["change_page"].get("next_offset") is not None:
            page = await tool.execute(
                {"action": "inspect", "offset": page["change_page"]["next_offset"]}
            )
            seen.extend(change["id"] for change in page["changes"])
        # The final page omits next_offset entirely; absence is the signal
        # that there is nothing further, so a caller cannot mistake a null
        # cursor for an unread page.
        assert "next_offset" not in page["change_page"]

    assert len(seen) == len(set(seen)) == 56


@pytest.mark.asyncio
async def test_a_page_of_changes_survives_the_llm_history_bound(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    """The default page has to fit whole, or paging just moves the cut."""

    from backend.core.agent.loop.messages import TOOL_RESULT_HISTORY_CHARS

    branch = _branch(db_session, project, "bounded")
    # Worst case: display_name is stored up to 512 chars.
    _changes(db_session, project, branch, count=56, prefix="p" * 508)
    tool = _tool(session_factory, project, admin_user)

    with selected_branch_scope(branch.id):
        result = await tool.execute({"action": "inspect"})
        with_summaries = await tool.execute({"action": "inspect", "include_summaries": True})

        # Shortening a page must not lose changes: paging still enumerates all
        # 56, and the caller is told the page was cut by size rather than data.
        assert result["change_page"]["shortened_to_fit"] is True
        seen: list[str] = [change["id"] for change in result["changes"]]
        page = result
        while page["change_page"].get("next_offset") is not None:
            page = await tool.execute(
                {"action": "inspect", "offset": page["change_page"]["next_offset"]}
            )
            assert len(json.dumps(page)) < TOOL_RESULT_HISTORY_CHARS
            assert page["changes"], "a shortened page must still advance"
            seen.extend(change["id"] for change in page["changes"])

    assert len(json.dumps(result)) < TOOL_RESULT_HISTORY_CHARS
    assert len(json.dumps(with_summaries)) < TOOL_RESULT_HISTORY_CHARS
    assert len(seen) == len(set(seen)) == 56


@pytest.mark.asyncio
async def test_summaries_are_opt_in_and_previewed(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    branch = _branch(db_session, project, "summaries")
    _changes(db_session, project, branch, count=2)
    tool = _tool(session_factory, project, admin_user)

    with selected_branch_scope(branch.id):
        without = await tool.execute({"action": "inspect"})
        with_summaries = await tool.execute({"action": "inspect", "include_summaries": True})

    assert all("summary" not in change for change in without["changes"])
    assert all(change["summary"].endswith("...") for change in with_summaries["changes"])


@pytest.mark.asyncio
async def test_filters_narrow_both_the_page_and_bulk_staging(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    branch = _branch(db_session, project, "filtered")
    _changes(db_session, project, branch, count=20, kind="entity")
    _changes(db_session, project, branch, count=5, kind="datatable", prefix="Prospect table")
    tool = _tool(session_factory, project, admin_user)

    with selected_branch_scope(branch.id):
        page = await tool.execute({"action": "inspect", "kinds": ["datatable"]})
        assert page["change_page"]["total"] == 5
        assert {change["kind"] for change in page["changes"]} == {"datatable"}

        staged = await tool.execute(
            {
                "action": "set_staged",
                "staged": True,
                "all_matching": True,
                "kinds": ["entity"],
            }
        )
        assert staged["staging"] == {"staged": True, "applied": 20, "skipped": []}
        assert staged["change_summary"]["by_state"] == {"staged": 20, "untracked": 5}

        unstaged = await tool.execute(
            {"action": "set_staged", "staged": False, "all_matching": True, "search": "prospect 00"}
        )
        assert unstaged["staging"]["applied"] == 10


@pytest.mark.asyncio
async def test_bulk_change_ids_stage_together_and_report_skips(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    branch = _branch(db_session, project, "bulk-ids")
    changes = _changes(db_session, project, branch, count=4)
    stateless = changes[0]
    stateless.after_fingerprint = None
    db_session.add(stateless)
    db_session.commit()
    tool = _tool(session_factory, project, admin_user)

    with selected_branch_scope(branch.id):
        result = await tool.execute(
            {
                "action": "set_staged",
                "staged": True,
                "change_ids": [str(change.id) for change in changes],
            }
        )

    assert result["staging"]["applied"] == 3
    assert result["staging"]["skipped"] == [
        {
            "id": str(stateless.id),
            "name": stateless.display_name,
            "reason": "no current state",
        }
    ]
    remaining = db_session.exec(
        select(ProjectBranchChange)
        .where(ProjectBranchChange.branch_id == branch.id)
        .where(ProjectBranchChange.staged == False)  # noqa: E712
    ).all()
    assert [change.id for change in remaining] == [stateless.id]


@pytest.mark.asyncio
async def test_log_lists_commits_newest_first_and_show_returns_one_change_in_full(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    branch = _branch(db_session, project, "history")
    changes = _changes(db_session, project, branch, count=3)
    tool = _tool(session_factory, project, admin_user)

    with selected_branch_scope(branch.id):
        await tool.execute(
            {"action": "set_staged", "staged": True, "change_ids": [str(changes[0].id)]}
        )
        await tool.execute({"action": "commit", "message": "first table"})
        await tool.execute(
            {"action": "set_staged", "staged": True, "change_ids": [str(changes[1].id)]}
        )
        await tool.execute({"action": "commit", "message": "second table"})
        log = await tool.execute({"action": "log"})
        shown = await tool.execute({"action": "show", "change_id": str(changes[0].id)})

    assert [commit["message"] for commit in log["commits"]] == ["second table", "first table"]
    assert log["commits"][0]["is_head"] is True
    # The tree is cumulative: the second commit promotes both resources.
    assert [commit["promotes"] for commit in log["commits"]] == [2, 1]
    assert log["commits"][0]["parent_commit_id"] == log["commits"][1]["id"]
    assert log["commit_page"]["total"] == 2

    assert shown["change"]["name"] == changes[0].display_name
    assert shown["change"]["state"] == "committed"
    assert shown["change"]["summary"] == "a" * 400
    assert shown["change"]["fingerprints"]["committed"] == changes[0].after_fingerprint


@pytest.mark.asyncio
async def test_show_bounds_an_oversized_change_instead_of_being_cut(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    from backend.core.agent.loop.messages import TOOL_RESULT_HISTORY_CHARS

    branch = _branch(db_session, project, "big-change")
    change = _changes(db_session, project, branch, count=1)[0]
    change.details = {"rows": ["x" * 200 for _ in range(60)]}
    db_session.add(change)
    db_session.commit()
    tool = _tool(session_factory, project, admin_user)

    with selected_branch_scope(branch.id):
        shown = await tool.execute({"action": "show", "change_id": str(change.id)})

    assert len(json.dumps(shown)) < TOOL_RESULT_HISTORY_CHARS
    assert shown["change"]["details"] is None
    assert shown["change"]["details_omitted"]["chars"] > TOOL_RESULT_HISTORY_CHARS


@pytest.mark.asyncio
async def test_show_a_commit_lists_what_it_would_promote(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    branch = _branch(db_session, project, "show-commit")
    _changes(db_session, project, branch, count=3)
    tool = _tool(session_factory, project, admin_user)

    with selected_branch_scope(branch.id):
        await tool.execute({"action": "set_staged", "staged": True, "all_matching": True})
        await tool.execute({"action": "commit", "message": "all three"})
        log = await tool.execute({"action": "log"})
        shown = await tool.execute(
            {"action": "show", "commit_id": log["commits"][0]["id"], "limit": 2}
        )

    assert shown["commit"]["message"] == "all three"
    assert shown["commit"]["promotes"] == 3
    assert shown["entry_page"] == {
        "total": 3,
        "returned": 2,
        "offset": 0,
        "next_offset": 2,
    }


@pytest.mark.asyncio
async def test_revert_writes_a_child_commit_that_drops_the_reverted_work(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    branch = _branch(db_session, project, "revertible")
    changes = _changes(db_session, project, branch, count=3)
    tool = _tool(session_factory, project, admin_user)

    with selected_branch_scope(branch.id):
        await tool.execute({"action": "set_staged", "staged": True, "all_matching": True})
        await tool.execute({"action": "commit", "message": "everything"})
        reverted = await tool.execute(
            {
                "action": "revert",
                "message": "drop the scratch table",
                "change_ids": [str(changes[2].id)],
            }
        )
        log = await tool.execute({"action": "log"})
        remaining = await tool.execute({"action": "inspect"})

    assert reverted["ok"] is True, reverted.get("error")
    assert reverted["revert"]["reverted"] == [changes[2].display_name]
    assert reverted["revert"]["promotes"] == 2
    # History is not rewritten: the original commit survives in the log.
    assert [commit["message"] for commit in log["commits"]] == [
        "drop the scratch table",
        "everything",
    ]
    # The reverted resource is back to uncommitted and unstaged, so a later
    # commit cannot silently re-promote it.
    db_session.expire_all()
    reverted_change = db_session.get(ProjectBranchChange, changes[2].id)
    assert reverted_change is not None
    assert reverted_change.committed_fingerprint is None
    assert reverted_change.staged is False
    assert remaining["change_summary"]["by_state"] == {"committed": 2, "untracked": 1}


@pytest.mark.asyncio
async def test_revert_by_commit_id_drops_only_what_that_commit_introduced(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    branch = _branch(db_session, project, "revert-commit")
    changes = _changes(db_session, project, branch, count=2)
    tool = _tool(session_factory, project, admin_user)

    with selected_branch_scope(branch.id):
        await tool.execute(
            {"action": "set_staged", "staged": True, "change_ids": [str(changes[0].id)]}
        )
        await tool.execute({"action": "commit", "message": "keep this"})
        await tool.execute(
            {"action": "set_staged", "staged": True, "change_ids": [str(changes[1].id)]}
        )
        second = await tool.execute({"action": "commit", "message": "regrettable"})
        log = await tool.execute({"action": "log"})
        second_id = log["commits"][0]["id"]
        reverted = await tool.execute(
            {"action": "revert", "commit_id": second_id, "message": "undo regrettable"}
        )
        summary = await tool.execute({"action": "inspect"})

    assert second["ok"] is True
    assert reverted["revert"]["reverted"] == [changes[1].display_name]
    assert reverted["revert"]["promotes"] == 1
    assert summary["change_summary"]["by_state"] == {"committed": 1, "untracked": 1}


@pytest.mark.asyncio
async def test_revert_refuses_when_the_resource_moved_on_after_the_commit(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    branch = _branch(db_session, project, "revert-conflict")
    changes = _changes(db_session, project, branch, count=2)
    tool = _tool(session_factory, project, admin_user)

    with selected_branch_scope(branch.id):
        await tool.execute({"action": "set_staged", "staged": True, "all_matching": True})
        first = await tool.execute({"action": "commit", "message": "v1"})
        assert first["ok"] is True
        log = await tool.execute({"action": "log"})
        first_id = log["commits"][0]["id"]

        # The resource is edited and committed again after the commit we then
        # try to revert.
        moved = db_session.get(ProjectBranchChange, changes[0].id)
        assert moved is not None
        moved.after_fingerprint = "fingerprint-moved"
        db_session.add(moved)
        db_session.commit()
        await tool.execute(
            {"action": "set_staged", "staged": True, "change_ids": [str(changes[0].id)]}
        )
        await tool.execute({"action": "commit", "message": "v2"})

        conflicted = await tool.execute(
            {"action": "revert", "commit_id": first_id, "message": "undo v1"}
        )

    assert conflicted["ok"] is False
    assert "changed after the commit being reverted" in conflicted["error"]
    assert changes[0].display_name in conflicted["error"]


@pytest.mark.asyncio
async def test_revert_before_any_commit_is_refused(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    branch = _branch(db_session, project, "revert-empty")
    changes = _changes(db_session, project, branch, count=1)
    tool = _tool(session_factory, project, admin_user)

    with selected_branch_scope(branch.id):
        result = await tool.execute(
            {"action": "revert", "message": "undo", "change_ids": [str(changes[0].id)]}
        )

    assert result["ok"] is False
    assert "nothing has been committed" in result["error"]


@pytest.mark.asyncio
async def test_unknown_state_filter_is_refused_with_the_valid_set(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    branch = _branch(db_session, project, "bad-filter")
    tool = _tool(session_factory, project, admin_user)

    with selected_branch_scope(branch.id):
        result = await tool.execute({"action": "inspect", "states": ["pending"]})

    assert result["ok"] is False
    assert "unknown change state" in result["error"]


@pytest.mark.asyncio
async def test_staging_without_a_selector_is_refused(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    branch = _branch(db_session, project, "no-selector")
    _changes(db_session, project, branch, count=1)
    tool = _tool(session_factory, project, admin_user)

    with selected_branch_scope(branch.id):
        result = await tool.execute({"action": "set_staged", "staged": True})

    assert result["ok"] is False
    assert "change_id" in result["error"]


@pytest.mark.asyncio
async def test_conflicts_lists_every_obstacle_with_the_id_that_resolves_it(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    """Forty-two duplicates must arrive as forty-two addressable rows.

    Reported as five example strings holding EntityRelationship primary keys,
    the set was neither complete nor actionable: nothing there is a change_id,
    and nothing lets the caller recompute the rest. The only remaining move
    was reverting the whole commit and losing the good work with it.
    """

    from backend.models.knowledge.entities import Entity, EntityRelationship
    from backend.modules.project_branches.branches import (
        commit_staged_changes,
        record_branch_change,
        set_change_staged,
    )

    source = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="org",
        canonical_name="Cascadia Outfitters",
        properties={},
        source_locator={"url": "https://example.test/a"},
    )
    target = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="org",
        canonical_name="Northstar Athletics",
        properties={},
        source_locator={"url": "https://example.test/b"},
    )
    db_session.add(source)
    db_session.add(target)
    db_session.flush()
    branch = _branch(db_session, project, "prospecting")

    for index in range(42):
        db_session.add(
            EntityRelationship(
                tenant_id=project.tenant_id,
                project_id=project.id,
                from_entity_id=source.id,
                to_entity_id=target.id,
                relationship_type=f"candidacy_for_organization_{index:02d}",
                properties={},
                source_locator={"url": "https://example.test/main"},
            )
        )
    db_session.commit()

    with selected_branch_scope(branch.id):
        for index in range(42):
            duplicate = EntityRelationship(
                tenant_id=project.tenant_id,
                project_id=project.id,
                project_branch_id=branch.id,
                from_entity_id=source.id,
                to_entity_id=target.id,
                relationship_type=f"candidacy_for_organization_{index:02d}",
                properties={},
                source_locator={"url": "https://example.test/main"},
            )
            db_session.add(duplicate)
            db_session.flush()
            change = record_branch_change(
                db_session,
                project_id=project.id,
                tenant_id=project.tenant_id,
                resource_kind="relationship",
                resource_id=duplicate.id,
                display_name=duplicate.relationship_type,
            )
            set_change_staged(
                db_session, branch=branch, change_id=change.id, staged=True, actor_id=None
            )
        commit_staged_changes(
            db_session, branch=branch, actor_id=None, message="prospect relationships"
        )
        db_session.commit()

    tool = _tool(session_factory, project, admin_user)
    with selected_branch_scope(branch.id):
        first = await tool.execute({"action": "conflicts"})
        assert first["conflict_page"]["total"] == 42

        seen: list[str] = [row["change_id"] for row in first["conflicts"]]
        page = first
        while page["conflict_page"].get("next_offset") is not None:
            page = await tool.execute(
                {"action": "conflicts", "offset": page["conflict_page"]["next_offset"]}
            )
            seen.extend(row["change_id"] for row in page["conflicts"])

    # Every conflict is addressable, and the whole set is reachable.
    assert len(seen) == len(set(seen)) == 42
    assert all(change_id is not None for change_id in seen)
    resolvable = db_session.exec(
        select(ProjectBranchChange).where(
            ProjectBranchChange.branch_id == branch.id,
        )
    ).all()
    assert {str(change.id) for change in resolvable} >= set(seen)

    # These are already in Main, so nothing needs deciding and the merge is
    # not blocked by them.
    assert all(row["auto_skippable"] for row in first["conflicts"])
    assert first["blocking"] == 0


@pytest.mark.asyncio
async def test_discard_uncommitted_action_restores_inherited_main_entity(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    athlete = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="athlete",
        canonical_name="Kelly Example",
        aliases=[],
        properties={"roster_id": "K1"},
        mention_count=1,
        source_locator={"row": 1},
    )
    db_session.add(athlete)
    db_session.commit()
    branch = _branch(db_session, project, "discard-working-copy")
    with selected_branch_scope(branch.id):
        working = ensure_working_copy(
            db_session,
            athlete,
            resource_kind="entity",
            display_name=athlete.canonical_name,
        )
        db_session.commit()
        working_id = working.id

    tool = _tool(session_factory, project, admin_user)
    with selected_branch_scope(branch.id):
        result = await tool.execute(
            {
                "action": "discard_uncommitted",
                "all_matching": True,
                "kinds": ["entity"],
                "states": ["untracked"],
            }
        )

    assert result["ok"] is True, result.get("error")
    assert result["discarded"] == {
        "discarded_changes": 1,
        "discarded_rows": {"entity": 1},
    }
    assert db_session.get(Entity, athlete.id) is not None
    assert db_session.get(Entity, working_id) is None


@pytest.mark.asyncio
async def test_inspect_defers_full_checks_on_an_oversized_branch(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Past the inline bound, inspect answers from grouped counts.

    The full checks materialize every change and commit entry as ORM rows;
    a 226k-change production branch turned every inspect into minutes and
    the tool into a timeout. The bounded envelope keeps the whole-branch
    counts honest, says why the verdict is deferred, and leaves the real
    gate where it always was: the merge run.
    """
    import backend.core.agent.project_branch_disclosure as disclosure_module
    import backend.core.agent.project_branch_tool as tool_module
    import backend.modules.project_branches.branch_checks as branch_checks_module

    monkeypatch.setattr(branch_checks_module, "INLINE_BRANCH_CHECKS_MAX_ROWS", 10)
    monkeypatch.setattr(tool_module, "INLINE_BRANCH_CHECKS_MAX_ROWS", 10)
    monkeypatch.setattr(disclosure_module, "INLINE_BRANCH_CHECKS_MAX_ROWS", 10)
    branch = _branch(db_session, project, "oversized")
    _changes(db_session, project, branch, count=15)
    tool = _tool(session_factory, project, admin_user)

    with selected_branch_scope(branch.id):
        result = await tool.execute({"action": "inspect"})

    assert result["ok"] is True
    assert result["ready"] is False
    (check,) = result["checks"]
    assert check["name"] == "inline_checks_deferred"
    assert "merge worker computes the full readiness verdict" in check["detail"]
    # NOTHING past the bound walks the whole change set: per-state counts
    # are deferred (a churned production branch made each grouped scan a
    # 13-second query), and the totals are stated lower bounds from a
    # capped probe. Paging still advances past the bound rather than
    # trusting the capped total as "everything".
    assert result["untracked_count"] == 0
    assert result["staged_count"] == 0
    assert result["change_summary"]["total"] == 11
    assert result["change_summary"]["total_is_lower_bound"] is True
    assert result["change_page"]["total"] == 11
    assert result["change_page"]["total_is_lower_bound"] is True
    assert result["change_page"]["next_offset"] == len(result["changes"])


@pytest.mark.asyncio
async def test_inspect_below_the_bound_still_runs_the_full_checks(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    branch = _branch(db_session, project, "small-enough")
    _changes(db_session, project, branch, count=3)
    tool = _tool(session_factory, project, admin_user)

    with selected_branch_scope(branch.id):
        result = await tool.execute({"action": "inspect"})

    check_names = {check["name"] for check in result["checks"]}
    assert "inline_checks_deferred" not in check_names
    assert "committed_changes" in check_names


@pytest.mark.asyncio
async def test_conflicts_refuses_an_oversized_branch_with_the_way_forward(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The tool module binds the bound at import time, so patch its binding —
    # not the defining module's.
    import backend.core.agent.project_branch_tool as tool_module

    monkeypatch.setattr(tool_module, "INLINE_BRANCH_CHECKS_MAX_ROWS", 10)
    branch = _branch(db_session, project, "oversized-conflicts")
    _changes(db_session, project, branch, count=15)
    tool = _tool(session_factory, project, admin_user)

    with selected_branch_scope(branch.id):
        result = await tool.execute({"action": "conflicts"})

    assert result["ok"] is False
    assert "too large for inline conflict listing" in result["error"]
    assert "merge" in result["error"]


def test_bulk_change_recording_matches_the_single_row_upsert(
    db_session: Session,
    project: Project,
) -> None:
    """Same conflict target, same overwrite semantics, one statement per 1,000.

    The single-row path issued one INSERT..ON CONFLICT round trip per
    resource; a 475k-entity materialization made that 475k statements and
    churned the change ledger into the bloat behind the 13-second counts.
    The bulk writer must be indistinguishable row-for-row.
    """
    from backend.modules.project_branches.branches import (
        record_branch_change,
        record_branch_changes_bulk,
    )

    branch = _branch(db_session, project, "bulk-writer")
    existing_id = uuid.uuid4()
    fresh_id = uuid.uuid4()
    with selected_branch_scope(branch.id):
        seeded = record_branch_change(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            resource_kind="entity",
            resource_id=existing_id,
            display_name="Before Bulk",
            details={"v": 1},
        )
        assert seeded is not None
        db_session.commit()
        recorded = record_branch_changes_bulk(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            rows=[
                {
                    "resource_kind": "entity",
                    "resource_id": existing_id,
                    "display_name": "After Bulk",
                    "details": {"v": 2},
                },
                {
                    "resource_kind": "entity",
                    "resource_id": fresh_id,
                    "display_name": "Fresh Row",
                    "details": {"v": 1},
                },
            ],
        )
        db_session.commit()
    assert recorded == 2

    rows = {
        change.resource_id: change
        for change in db_session.exec(
            select(ProjectBranchChange).where(ProjectBranchChange.branch_id == branch.id)
        ).all()
    }
    assert set(rows) == {existing_id, fresh_id}
    updated = rows[existing_id]
    assert updated.id == seeded.id, "conflict must UPDATE the existing row, not duplicate"
    assert updated.display_name == "After Bulk"
    assert updated.staged is False and updated.staged_fingerprint is None
    assert rows[fresh_id].display_name == "Fresh Row"


def test_capped_count_touches_bounded_work(
    db_session: Session,
    project: Project,
) -> None:
    from backend.modules.project_branches.branches import count_branch_changes_capped

    branch = _branch(db_session, project, "capped-count")
    _changes(db_session, project, branch, count=7)
    assert count_branch_changes_capped(db_session, branch, cap=10) == 7
    assert count_branch_changes_capped(db_session, branch, cap=3) == 4  # cap + 1, no further


def test_multi_row_insert_cannot_smuggle_a_foreign_branch_row(
    db_session: Session,
    project: Project,
) -> None:
    """The bulk-DML guard enumerates EVERY row of a multi-row VALUES insert.

    The guard's multi-row support reads SQLAlchemy's ``_m<N>`` bind-name
    scheme (row 0 keeps the bare name); this pins that behavior so a future
    SQLAlchemy upgrade changing multiparam naming fails a test instead of
    silently letting a cross-branch row hide inside a thousand-correct-row
    batch.
    """
    from sqlalchemy.dialects.postgresql import insert as pg_insert

    mine = _branch(db_session, project, "guard-mine")
    theirs = _branch(db_session, project, "guard-theirs")

    def _row(branch_id: uuid.UUID) -> dict:
        rid = uuid.uuid4()
        return {
            "id": uuid.uuid4(),
            "created_at": datetime.now(timezone.utc),
            "updated_at": datetime.now(timezone.utc),
            "tenant_id": project.tenant_id,
            "project_id": project.id,
            "branch_id": branch_id,
            "resource_kind": "entity",
            "resource_id": rid,
            "logical_resource_id": rid,
            "display_name": "guard probe",
            "change_type": "created",
            "staged": False,
            "after_fingerprint": "fp",
            "details": {},
        }

    with selected_branch_scope(mine.id):
        smuggle = pg_insert(ProjectBranchChange).values([_row(mine.id), _row(theirs.id)])
        with pytest.raises(BranchScopeViolation, match="does not target the selected"):
            db_session.execute(smuggle)
        db_session.rollback()

    # And the all-correct batch passes: the guard is a filter, not a wall.
    with selected_branch_scope(mine.id):
        db_session.execute(
            pg_insert(ProjectBranchChange).values([_row(mine.id), _row(mine.id)])
        )
        db_session.rollback()
