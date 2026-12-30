"""Agent control surface for disciplined project-branch delivery."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError
from sqlmodel import col, select

from backend.core.agent import permissions
from backend.core.agent.contracts import Tool
from backend.core.agent.key_origin import agent_merge_requested_via
from backend.core.agent.loop.messages import TOOL_RESULT_HISTORY_CHARS
from backend.core.agent.loop.model_payload import PageSpec, page_envelope, serialized_bytes
from backend.core.agent.permissions import ToolPreview
from backend.core.agent.project_branch_disclosure import (
    HISTORY_BOUND_UTILISATION,
    SUMMARY_PREVIEW_CHARS,
    branch_access,
    change_page,
    disclosed_checks,
    name_preview,
    preview,
    run_payload,
    visible_conflicts,
)
from backend.core.agent.project_branch_tool_text import BRANCH_TOOL_DESCRIPTION
from backend.core.agent.provenance import provenance_marker
from backend.core.agent.tool_previews import render_value
from backend.core.auth.asset_capability import verify_project_capability
from backend.core.auth.base import AuthUser
from backend.core.ontology.branch_scope import (
    BranchScopeViolation,
    current_project_branch_id,
    pin_project_branch,
    selected_branch_scope,
)
from backend.core.ontology.branch_visibility import is_main_owned, owned_by_clause
from backend.models.assets.graph_executions import (
    AssetGraphExecution,
    AssetGraphExecutionStatus,
)
from backend.models.communications.agent_goals import ConversationAgentGoal
from backend.models.communications.conversations import (
    Conversation,
    ConversationWorkspaceTab,
    Message,
)
from backend.models.project_branches import (
    ProjectBranch,
    ProjectBranchChange,
    ProjectBranchCommit,
    ProjectBranchMergeRun,
)
from backend.models.projects.projects import Project
from backend.modules.project_branches.branch_change_queries import (
    branch_changes_query,
    stage_selection,
)
from backend.modules.project_branches.branch_checks import (
    INLINE_BRANCH_CHECKS_MAX_ROWS,
    NAMED_MODELS,
    bounded_branch_checks,
    branch_conflicts,
)
from backend.modules.project_branches.branch_conflicts import (
    ALREADY_IN_MAIN,
    CONTENT_IN_MAIN,
    MAIN_DIVERGED,
    NAME_TAKEN_IN_MAIN,
)
from backend.modules.project_branches.branches import (
    CHANGE_STATES,
    commit_entry_counts,
    commit_staged_changes,
    count_branch_changes_capped,
    count_branch_commits,
    enqueue_branch_run,
    latest_branch_commit,
    list_branch_commits,
    list_commit_entries,
    request_branch_run_cancel,
    revert_committed_changes,
)
from backend.modules.project_branches.discard import (
    DISCARDABLE_KINDS,
    discard_uncommitted_graph_changes,
)
from backend.modules.project_branches.lifecycle import restore_project_branch
from backend.modules.project_branches.rebase import rebase_branch_edits
from backend.modules.project_branches.service import create_project_branch
from backend.modules.project_branches.stage_state import load_stage_state, staging_view

# Tool results are bounded in LLM history (see
# ``backend.core.agent.loop.messages``), so an unpaged change list was silently
# cut mid-array: the agent could see neither the rest of the changes nor the
# fact that it had been truncated. The page is small enough to survive that
# bound intact, and every response carries the real total plus a next_offset,
# so the agent always knows what it has not seen and how to reach it.
_DEFAULT_CHANGE_PAGE = 10
_MAX_CHANGE_PAGE = 100
_MAX_BULK_CHANGE_IDS = 500
_DEFAULT_LOG_PAGE = 20
_DEFAULT_CONFLICT_PAGE = 25
_MAX_FILTER_TERMS = 50
_MAX_SEARCH_CHARS = 256
# Actions that only read: never gated, never previewed, never provenance-marked.
_READ_ACTIONS = frozenset({"inspect", "get_run", "show", "log", "conflicts"})


def _page_window(tool_input: dict[str, Any], default: int) -> tuple[int, int]:
    """One reading of limit/offset for every paged action."""

    try:
        limit = default if tool_input.get("limit") is None else int(tool_input["limit"])
        offset = max(0, int(tool_input.get("offset") or 0))
    except (TypeError, ValueError):
        limit, offset = default, 0
    return max(1, min(limit, _MAX_CHANGE_PAGE)), offset


#: Result collections this tool can be asked for more of. The loop reads this
#: when it has to shorten a result, so a bounded page still carries the exact
#: call that returns the rest. ``envelope_path`` keeps this tool's own
#: ``change_page`` counts in step when the bound shortens the page further.
_PAGED_COLLECTIONS = {
    "changes": PageSpec(
        path="changes",
        envelope_path="change_page",
        carry_params=("action", "kinds", "states", "staged", "search", "include_summaries"),
    ),
    "commits": PageSpec(
        path="commits",
        envelope_path="commit_page",
        carry_params=("action",),
    ),
    "entries": PageSpec(
        path="entries",
        envelope_path="entry_page",
        carry_params=("action", "commit_id"),
    ),
    "conflicts": PageSpec(
        path="conflicts",
        envelope_path="conflict_page",
        carry_params=("action", "reasons"),
    ),
}


class ProjectBranchTool(Tool):
    """Create, inspect, stage, commit, and merge the checked-out project branch."""

    def __init__(
        self,
        session_factory,
        project_id: uuid.UUID,
        user_id: uuid.UUID,
        *,
        auth_user: AuthUser | None,
        conversation_id: uuid.UUID | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._project_id = project_id
        self._user_id = user_id
        self._auth_user = auth_user
        # Carries the API keys the conversation's work traces back to.
        self._conversation_id = conversation_id

    def name(self) -> str:
        return "control_project_branch"

    def schema(self) -> dict:
        return {
            "name": self.name(),
            "description": BRANCH_TOOL_DESCRIPTION,
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": [
                            "create",
                            "inspect",
                            "show",
                            "log",
                            "conflicts",
                            "set_staged",
                            "commit",
                            "discard_uncommitted",
                            "revert",
                            "rebase",
                            "merge",
                            "delete",
                            "restore",
                            "recover_leftovers",
                            "switch_to_main",
                            "get_run",
                            "cancel_run",
                        ],
                    },
                    "change_id": {"type": "string", "format": "uuid"},
                    "reasons": {
                        "type": "array",
                        "items": {
                            "type": "string",
                            "enum": [
                                ALREADY_IN_MAIN,
                                CONTENT_IN_MAIN,
                                NAME_TAKEN_IN_MAIN,
                                MAIN_DIVERGED,
                            ],
                        },
                        "maxItems": _MAX_FILTER_TERMS,
                        "description": "Narrow conflicts to these reasons.",
                    },
                    "change_ids": {
                        "type": "array",
                        "items": {"type": "string", "format": "uuid"},
                        "maxItems": _MAX_BULK_CHANGE_IDS,
                        "description": (
                            "Stage, unstage, revert, or discard these changes in one call."
                        ),
                    },
                    "all_matching": {
                        "type": "boolean",
                        "description": (
                            "Apply staged to every change matching kinds/states/"
                            "search, like `git add -A`. Ignores change_id(s)."
                        ),
                    },
                    "staged": {"type": "boolean"},
                    "kinds": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Filter to these resource kinds.",
                    },
                    "states": {
                        "type": "array",
                        "items": {"type": "string", "enum": list(CHANGE_STATES)},
                        "description": "Filter to these change states.",
                    },
                    "search": {
                        "type": "string",
                        "maxLength": 256,
                        "description": "Case-insensitive match on the change name.",
                    },
                    "limit": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": _MAX_CHANGE_PAGE,
                        "description": f"Changes per page (default {_DEFAULT_CHANGE_PAGE}).",
                    },
                    "offset": {"type": "integer", "minimum": 0},
                    "include_summaries": {
                        "type": "boolean",
                        "description": "Include each change's summary text in the page.",
                    },
                    "message": {"type": "string", "maxLength": 512},
                    "run_id": {"type": "string", "format": "uuid"},
                    "leave_uncommitted": {
                        "type": "integer",
                        "minimum": 1,
                        "description": (
                            "merge only: leave exactly this many uncommitted changes "
                            "on the branch. Only when the operator chose not to commit them."
                        ),
                    },
                    "branch_id": {
                        "type": "string",
                        "format": "uuid",
                        "description": (
                            "Exact deleted branch to restore, or merged branch whose "
                            "leftovers to recover."
                        ),
                    },
                    "confirm_committed": {
                        "type": "boolean",
                        "description": (
                            "Required to delete a branch that has commits, after the "
                            "operator explicitly confirms deletion."
                        ),
                    },
                    "commit_id": {
                        "type": "string",
                        "format": "uuid",
                        "description": (
                            "Commit to show (`git show <sha>`) or revert (`git revert <sha>`)."
                        ),
                    },
                    "resolutions": {
                        "type": "array",
                        "maxItems": _MAX_BULK_CHANGE_IDS,
                        "items": {
                            "type": "object",
                            "properties": {
                                "change_id": {"type": "string", "format": "uuid"},
                                "keep": {"type": "string", "enum": ["branch", "main"]},
                            },
                            "required": ["change_id", "keep"],
                        },
                        "description": (
                            "rebase only: for each named change, the side that wins its "
                            "contested fields, like `git merge -X ours|theirs` per resource. "
                            "Uncontested fields still merge normally."
                        ),
                    },
                    "name": {"type": "string", "minLength": 1, "maxLength": 256},
                },
                "required": ["action"],
            },
        }

    async def execute(self, tool_input: dict) -> Any:
        action = str(tool_input.get("action", "inspect"))
        if action in {"get_run", "cancel_run"}:
            try:
                requested_run_id = uuid.UUID(str(tool_input.get("run_id", "")))
            except ValueError:
                return {"ok": False, "error": "run_id must be a UUID"}
            with self._session_factory() as session:
                run = session.get(ProjectBranchMergeRun, requested_run_id)
                if run is None:
                    return self._control_asset_graph_run(
                        session,
                        run_id=requested_run_id,
                        cancel=action == "cancel_run",
                    )
                if run.project_id != self._project_id:
                    return {"ok": False, "error": "Project branch run not found."}
                if action == "cancel_run":
                    try:
                        self._require_branch_write(session)
                        request_branch_run_cancel(session, run=run)
                        session.commit()
                        session.refresh(run)
                    except (ValueError, TypeError) as exc:
                        return {"ok": False, "error": str(exc)}
                payload = run_payload(session, run)
                if run.action == "merge" and run.status == "succeeded":
                    payload["next_step"] = (
                        "The merged branch is read-only. Call switch_to_main before any other "
                        "work in this conversation."
                    )
                return {"ok": True, "run": payload}
        if action == "switch_to_main":
            return self._switch_to_main()
        if action == "recover_leftovers":
            return self._recover_leftovers(tool_input)
        if action == "restore":
            try:
                branch_id = uuid.UUID(str(tool_input.get("branch_id", "")))
            except ValueError:
                return {"ok": False, "error": "branch_id must be a UUID"}
            with self._session_factory() as session:
                try:
                    self._require_branch_write(session)
                    branch = session.get(ProjectBranch, branch_id)
                    if branch is None or branch.project_id != self._project_id:
                        return {"ok": False, "error": "Project branch not found."}
                    restore_project_branch(session, branch=branch, actor_id=self._user_id)
                    session.commit()
                except (ValueError, TypeError) as exc:
                    session.rollback()
                    return {"ok": False, "error": str(exc)}
                except IntegrityError:
                    session.rollback()
                    return {
                        "ok": False,
                        "error": "An active project branch with this name already exists.",
                    }
                return provenance_marker(
                    {
                        "ok": True,
                        "branch": {
                            "id": str(branch.id),
                            "name": branch.name,
                            "status": branch.status,
                        },
                        "restored": True,
                        "ui_refresh_required": True,
                    },
                    records=1,
                )
        project_branch_id = current_project_branch_id()
        if action == "create":
            return self._create_and_checkout_branch(tool_input)
        if project_branch_id is None:
            if action == "inspect":
                return {
                    "ok": True,
                    "branch": {
                        "id": None,
                        "name": "Main",
                        "status": "active",
                        "is_main": True,
                    },
                    "ready": True,
                    "changes": [],
                }
            return {
                "ok": False,
                "error": (
                    "Main is checked out. Create a feature branch before staging, "
                    "committing, or merging agent work."
                ),
            }
        run_id: str | None = None
        with self._session_factory() as session:
            try:
                if action not in _READ_ACTIONS:
                    self._require_branch_write(session)
            except (ValueError, TypeError) as exc:
                return {"ok": False, "error": str(exc)}
            branch = session.get(ProjectBranch, project_branch_id)
            if (
                branch is None
                or branch.project_id != self._project_id
                or branch.archived_at is not None
            ):
                return {"ok": False, "error": "The selected project branch is unavailable."}
            if action in {"show", "log", "conflicts"}:
                try:
                    if action == "conflicts":
                        return self._conflicts_page(session, branch=branch, tool_input=tool_input)
                    return self._read_history(
                        session, branch=branch, action=action, tool_input=tool_input
                    )
                except (ValueError, TypeError) as exc:
                    return {"ok": False, "error": str(exc)}
            staging: dict[str, Any] | None = None
            revert: dict[str, Any] | None = None
            discarded: dict[str, object] | None = None
            rebase: dict[str, Any] | None = None
            try:
                filters = self._change_filters(tool_input)
                if action == "set_staged":
                    staging = self._apply_staging(
                        session, branch=branch, tool_input=tool_input, filters=filters
                    )
                    session.commit()
                elif action == "commit":
                    message = str(tool_input.get("message") or "").strip()
                    if not message:
                        return {"ok": False, "error": "message is required"}
                    commit_staged_changes(
                        session,
                        branch=branch,
                        actor_id=self._user_id,
                        message=message,
                    )
                    session.commit()
                elif action == "discard_uncommitted":
                    if bool(tool_input.get("all_matching")):
                        kinds = set(filters.get("kinds") or [])
                        if not kinds or not kinds.issubset(DISCARDABLE_KINDS):
                            raise ValueError(
                                "all_matching discard requires kinds limited to "
                                + ", ".join(sorted(DISCARDABLE_KINDS))
                            )
                        targets = list(
                            branch_access(session, branch).readable(
                                branch_changes_query(session, branch, **filters)
                            )
                        )
                    else:
                        targets = self._resolve_changes(
                            session,
                            branch=branch,
                            tool_input=tool_input,
                            verb="discard",
                            selector_hint=", or all_matching=true with filters",
                        )
                    try:
                        discarded = discard_uncommitted_graph_changes(
                            session,
                            branch=branch,
                            changes=targets,
                            actor_id=self._user_id,
                        )
                        session.commit()
                    except IntegrityError as exc:
                        session.rollback()
                        raise ValueError(
                            "the selected graph working copies are still referenced; "
                            "discard their dependent uncommitted graph changes in the same call"
                        ) from exc
                elif action == "revert":
                    revert = self._apply_revert(session, branch=branch, tool_input=tool_input)
                    session.commit()
                elif action == "rebase":
                    try:
                        rebase = self._apply_rebase(session, branch=branch, tool_input=tool_input)
                        session.commit()
                    except IntegrityError as exc:
                        # Adopting Main's name can collide with a SIBLING
                        # working copy on this same branch: several kinds carry
                        # a unique name constraint scoped by
                        # ``project_branch_id``. Without this the operator gets
                        # a 500 and a poisoned session on the one action
                        # offered as the way out of a diverged branch.
                        session.rollback()
                        raise ValueError(
                            "rebasing would give two resources on this branch the same "
                            "name, which their type does not allow; rename or revert one "
                            "of them, then rebase again"
                        ) from exc
                elif action in {"merge", "delete"}:
                    run = enqueue_branch_run(
                        session,
                        branch=branch,
                        action=action,
                        actor_id=self._user_id,
                        confirm_committed=tool_input.get("confirm_committed") is True,
                        leave_uncommitted=(
                            int(tool_input["leave_uncommitted"])
                            if action == "merge" and tool_input.get("leave_uncommitted")
                            else None
                        ),
                        requested_via=(
                            agent_merge_requested_via(
                                session,
                                conversation_id=self._conversation_id,
                                auth_user=self._auth_user,
                                user_id=self._user_id,
                            )
                            if action == "merge"
                            else None
                        ),
                    )
                    session.commit()
                    run_id = str(run.id)
                elif action != "inspect":
                    return {"ok": False, "error": f"Unsupported action {action!r}"}
            except (ValueError, TypeError) as exc:
                return {"ok": False, "error": str(exc)}
            except BranchScopeViolation as exc:
                session.rollback()
                return {"ok": False, "error": f"Branch scope rejected this write: {exc}"}
            session.refresh(branch)
            # Bounded: on a branch past the inline-check row bound this is
            # grouped counts, not a full materialization of every change and
            # commit entry — the merge worker computes the real verdict.
            checks = disclosed_checks(
                bounded_branch_checks(session, branch), branch_access(session, branch)
            )
            envelope = {
                "ok": True,
                "branch": {
                    "id": str(branch.id),
                    "name": branch.name,
                    "status": branch.status,
                },
                **checks,
                **({"staging": staging} if staging is not None else {}),
                **({"revert": revert} if revert is not None else {}),
                **({"discarded": discarded} if discarded is not None else {}),
                **({"rebase": rebase} if rebase is not None else {}),
                **({"merge_run_id": run_id} if run_id else {}),
            }
            result = {
                **envelope,
                **self._change_page(
                    session,
                    branch=branch,
                    tool_input=tool_input,
                    filters=filters,
                    reserved_chars=serialized_bytes(envelope),
                ),
            }
        if run_id is not None:
            from backend.workers.project_branches import run_project_branch_actor

            run_project_branch_actor.send(run_id)
        return provenance_marker(result, records=1) if action not in _READ_ACTIONS else result

    def _recover_leftovers(self, tool_input: dict[str, Any]) -> Any:
        """Start the background run that reopens a merged branch's leftovers."""

        try:
            branch_id = uuid.UUID(str(tool_input.get("branch_id", "")))
        except ValueError:
            return {"ok": False, "error": "branch_id must be a UUID"}
        # From Main, as the API starts it: the merged branch is not the one
        # this conversation has checked out.
        with selected_branch_scope(None), self._session_factory() as session:
            try:
                self._require_branch_write(session)
                branch = session.get(ProjectBranch, branch_id)
                if branch is None or branch.project_id != self._project_id:
                    return {"ok": False, "error": "Project branch not found."}
                run = enqueue_branch_run(
                    session,
                    branch=branch,
                    action="recover_leftovers",
                    actor_id=self._user_id,
                )
                session.commit()
            except (ValueError, TypeError) as exc:
                session.rollback()
                return {"ok": False, "error": str(exc)}
            run_id, run_status = str(run.id), run.status
        if run_status == "queued":
            from backend.workers.project_branches import run_project_branch_actor

            run_project_branch_actor.send(run_id)
        return provenance_marker(
            {
                "ok": True,
                "run_id": run_id,
                "status": run_status,
                "next": (
                    "Wait with await_background_work and this run_id, then read get_run. "
                    "Its report names the recovered branch "
                    "(recovered_branch_id) and counts changes that could not be "
                    "recovered (unrecoverable_changes)."
                ),
                "ui_refresh_required": True,
            },
            records=1,
        )

    def _change_filters(self, tool_input: dict[str, Any]) -> dict[str, Any]:
        """Parse the shared kinds/states/search selector used by paging and staging."""

        kinds = tool_input.get("kinds")
        if kinds is not None and not isinstance(kinds, list):
            raise ValueError("kinds must be a list of resource kinds")
        if kinds and len(kinds) > _MAX_FILTER_TERMS:
            raise ValueError(f"filter on at most {_MAX_FILTER_TERMS} kinds")
        states = tool_input.get("states")
        if states is not None:
            if not isinstance(states, list):
                raise ValueError("states must be a list")
            unknown = [state for state in states if state not in CHANGE_STATES]
            if unknown:
                raise ValueError(
                    f"unknown change state(s) {unknown}; expected one of {list(CHANGE_STATES)}"
                )
        # The schema advertises these bounds, but a model can send anything, and
        # both feed straight into a query: an unbounded IN list or a huge ILIKE
        # pattern is a sequential scan the caller did not intend to ask for.
        search = str(tool_input.get("search") or "").strip()[:_MAX_SEARCH_CHARS]
        return {
            "kinds": [str(kind) for kind in kinds] if kinds else None,
            "states": [str(state) for state in states] if states else None,
            "search": search or None,
        }

    def _resolve_changes(
        self,
        session,
        *,
        branch: ProjectBranch,
        tool_input: dict[str, Any],
        verb: str,
        selector_hint: str = "",
    ) -> list[ProjectBranchChange]:
        """Resolve change_id/change_ids to rows, in the caller's order.

        Shared by staging and revert so the branch-ownership check cannot
        drift between them.
        """

        raw_ids = tool_input.get("change_ids")
        if raw_ids is None:
            raw_ids = [tool_input["change_id"]] if tool_input.get("change_id") else []
        if not isinstance(raw_ids, list) or not raw_ids:
            raise ValueError(f"provide change_id, change_ids{selector_hint}")
        if len(raw_ids) > _MAX_BULK_CHANGE_IDS:
            raise ValueError(f"{verb} at most {_MAX_BULK_CHANGE_IDS} changes per call")
        try:
            change_ids = [uuid.UUID(str(value)) for value in raw_ids]
        except ValueError as exc:
            raise ValueError("change_ids must be UUIDs") from exc
        found = {
            change.id: change
            for change in session.exec(
                select(ProjectBranchChange)
                .where(col(ProjectBranchChange.id).in_(change_ids))
                .where(ProjectBranchChange.branch_id == branch.id)
            ).all()
        }
        for hidden in branch_access(session, branch).hidden(found.values()):
            del found[hidden]
        missing = [str(value) for value in change_ids if value not in found]
        if missing:
            raise ValueError(f"branch change(s) not found: {', '.join(missing)}")
        return [found[value] for value in change_ids]

    def _apply_staging(
        self,
        session,
        *,
        branch: ProjectBranch,
        tool_input: dict[str, Any],
        filters: dict[str, Any],
    ) -> dict[str, Any]:
        if "staged" not in tool_input:
            raise ValueError("staged is required")
        staged = bool(tool_input.get("staged"))
        targets = None
        if not tool_input.get("all_matching"):
            targets = self._resolve_changes(
                session,
                branch=branch,
                tool_input=tool_input,
                verb="stage",
                selector_hint=", or all_matching=true with filters",
            )
        access = branch_access(session, branch)
        applied, skipped = stage_selection(
            session,
            branch=branch,
            changes=targets,
            filters=filters,
            staged=staged,
            actor_id=self._user_id,
            exclude_ids=sorted(
                access.hidden_in(branch_changes_query(session, branch, search=filters["search"]))
                if targets is None and filters.get("search")
                else ()
            ),
        )
        skipped, hidden_skipped = access.visible(skipped)
        return {
            "staged": staged,
            "applied": applied,
            # Named, never counted-and-dropped: a change with no current
            # fingerprint cannot be staged and the agent has to see which.
            "skipped": [
                {"id": str(change.id), "name": change.display_name, "reason": "no current state"}
                for change in skipped
            ],
            **({"hidden_skipped": hidden_skipped} if hidden_skipped else {}),
        }

    def _apply_rebase(
        self,
        session,
        *,
        branch: ProjectBranch,
        tool_input: dict[str, Any],
    ) -> dict[str, Any]:
        """Replay diverged branch edits onto current Main.

        Staging is cleared for every rebased resource (re-recording the change
        resets it), because what was staged was the pre-rebase content. The
        caller stages again after reviewing what the replay adopted.
        """

        outcomes = rebase_branch_edits(
            session,
            branch=branch,
            named_models=NAMED_MODELS,
            actor_id=self._user_id,
            resolutions=self._rebase_resolutions(tool_input),
        )
        rebased = [outcome for outcome in outcomes if outcome.rebased]
        unresolved = [outcome for outcome in outcomes if not outcome.rebased]
        return {
            "rebased": len(rebased),
            "unresolved": len(unresolved),
            "resources": [outcome.as_row() for outcome in outcomes],
            **(
                {
                    "note": (
                        "Rebased resources were unstaged because their content "
                        "changed; review and stage them again before committing."
                    )
                }
                if rebased
                else {}
            ),
        }

    @staticmethod
    def _rebase_resolutions(tool_input: dict[str, Any]) -> dict[uuid.UUID, str]:
        raw = tool_input.get("resolutions")
        if raw is None:
            return {}
        if not isinstance(raw, list):
            raise ValueError("resolutions must be a list of {change_id, keep} objects")
        if len(raw) > _MAX_BULK_CHANGE_IDS:
            raise ValueError(f"resolve at most {_MAX_BULK_CHANGE_IDS} changes per call")
        resolutions: dict[uuid.UUID, str] = {}
        for item in raw:
            if not isinstance(item, dict):
                raise ValueError("each resolution must be a {change_id, keep} object")
            try:
                change_id = uuid.UUID(str(item.get("change_id", "")))
            except ValueError as exc:
                raise ValueError("resolution change_id must be a UUID") from exc
            keep = str(item.get("keep", ""))
            if change_id in resolutions and resolutions[change_id] != keep:
                raise ValueError(f"change {change_id} was given two different resolutions")
            resolutions[change_id] = keep
        return resolutions

    def _conflicts_page(
        self,
        session,
        *,
        branch: ProjectBranch,
        tool_input: dict[str, Any],
    ) -> dict[str, Any]:
        """Every obstacle between this branch's commit and Main, addressably.

        The whole set is reachable, not a five-item sample: an agent that can
        see only five of forty-two duplicates cannot tell which of its changes
        to drop, and the only move left is reverting the entire commit --
        which is how good work got discarded alongside redundancy.
        """

        limit, offset = _page_window(tool_input, _DEFAULT_CONFLICT_PAGE)
        reasons = tool_input.get("reasons")
        if reasons is not None and not isinstance(reasons, list):
            raise ValueError("reasons must be a list")
        if reasons and len(reasons) > _MAX_FILTER_TERMS:
            raise ValueError(f"filter on at most {_MAX_FILTER_TERMS} reasons")
        # Conflict discovery materializes the branch's full change and commit
        # sets; past the inline bound that is minutes of work inside one tool
        # call, which reads as a hang. Refuse with the way forward instead.
        if (
            count_branch_changes_capped(session, branch, cap=INLINE_BRANCH_CHECKS_MAX_ROWS)
            > INLINE_BRANCH_CHECKS_MAX_ROWS
        ):
            raise ValueError(
                "this branch is too large for inline conflict listing "
                f"(above {INLINE_BRANCH_CHECKS_MAX_ROWS:,} changes); start the merge — "
                "the merge run computes the full conflict set and reports it, "
                "refusing only if a real check fails"
            )
        conflicts, hidden = visible_conflicts(
            branch_conflicts(session, branch), branch_access(session, branch)
        )
        if reasons:
            wanted = {str(reason) for reason in reasons}
            conflicts = [item for item in conflicts if item.reason in wanted]
        window = conflicts[offset : offset + limit]
        return {
            "ok": True,
            "branch": {"id": str(branch.id), "name": branch.name, "status": branch.status},
            "conflicts": [item.as_row() for item in window],
            "conflict_page": page_envelope(
                total=len(conflicts), offset=offset, returned=len(window)
            ),
            "blocking": sum(1 for item in conflicts if not item.auto_skippable),
            **({"hidden": hidden} if hidden else {}),
        }

    def _read_history(
        self,
        session,
        *,
        branch: ProjectBranch,
        action: str,
        tool_input: dict[str, Any],
    ) -> dict[str, Any]:
        """``git show`` for one change and ``git log`` for the branch."""

        branch_payload = {"id": str(branch.id), "name": branch.name, "status": branch.status}
        if action == "show":
            if tool_input.get("commit_id"):
                return self._show_commit(
                    session,
                    branch=branch,
                    branch_payload=branch_payload,
                    tool_input=tool_input,
                )
            try:
                change_id = uuid.UUID(str(tool_input.get("change_id", "")))
            except ValueError as exc:
                raise ValueError("change_id must be a UUID") from exc
            change = session.get(ProjectBranchChange, change_id)
            if (
                change is None
                or change.branch_id != branch.id
                or branch_access(session, branch).hidden([change])
            ):
                raise ValueError("branch change not found")
            view = staging_view(change, load_stage_state(session, branch.id))
            payload: dict[str, Any] = {
                "id": str(change.id),
                "kind": change.resource_kind,
                "name": change.display_name,
                "resource_id": str(change.resource_id),
                "logical_resource_id": str(change.logical_resource_id),
                "change_type": change.change_type,
                "state": view["state"],
                "staged": view["staged"],
                "summary": change.summary,
                "details": change.details,
                "fingerprints": {
                    "before": change.before_fingerprint,
                    "after": change.after_fingerprint,
                    "staged": view["staged_fingerprint"],
                    "committed": change.committed_fingerprint,
                },
                "staged_at": view["staged_at"],
                "updated_at": change.updated_at.isoformat() if change.updated_at else None,
            }
            # ``details`` is arbitrary JSONB, so show can still overrun the
            # history bound. Drop the largest field and say so, rather than
            # handing back a payload that gets cut mid-object.
            budget = int(HISTORY_BOUND_UTILISATION * TOOL_RESULT_HISTORY_CHARS)
            size = serialized_bytes(payload)
            if size > budget:
                payload["details"] = None
                payload["details_omitted"] = {
                    "reason": "too large for one tool result",
                    "chars": serialized_bytes(change.details),
                }
                size = serialized_bytes(payload)
            if size > budget and payload["summary"]:
                payload["summary"] = preview(payload["summary"], SUMMARY_PREVIEW_CHARS)
                payload["summary_truncated"] = True
            return {"ok": True, "branch": branch_payload, "change": payload}
        limit, offset = _page_window(tool_input, _DEFAULT_LOG_PAGE)
        total = count_branch_commits(session, branch)
        commits = list_branch_commits(session, branch, limit=limit, offset=offset)
        counts = commit_entry_counts(session, commits)
        head = latest_branch_commit(session, branch)
        return {
            "ok": True,
            "branch": branch_payload,
            "commits": [
                {
                    "id": str(commit.id),
                    "message": commit.message,
                    "created_at": commit.created_at.isoformat() if commit.created_at else None,
                    "parent_commit_id": (
                        str(commit.parent_commit_id) if commit.parent_commit_id else None
                    ),
                    # The tree is cumulative, so this is what a merge at that
                    # commit would promote, not what the commit changed.
                    "promotes": counts.get(commit.id, 0),
                    "is_head": head is not None and commit.id == head.id,
                }
                for commit in commits
            ],
            "commit_page": page_envelope(total=total, offset=offset, returned=len(commits)),
        }

    def _show_commit(
        self,
        session,
        *,
        branch: ProjectBranch,
        branch_payload: dict[str, Any],
        tool_input: dict[str, Any],
    ) -> dict[str, Any]:
        """``git show <sha>``: what that commit would promote, paged."""

        try:
            commit_id = uuid.UUID(str(tool_input.get("commit_id")))
        except ValueError as exc:
            raise ValueError("commit_id must be a UUID") from exc
        commit = session.get(ProjectBranchCommit, commit_id)
        if commit is None or commit.branch_id != branch.id:
            raise ValueError("branch commit not found")
        limit, offset = _page_window(tool_input, _DEFAULT_CHANGE_PAGE)
        entries, hidden = branch_access(session, branch).visible(
            list_commit_entries(session, commit)
        )
        window = entries[offset : offset + limit]
        return {
            "ok": True,
            "branch": branch_payload,
            "commit": {
                "id": str(commit.id),
                "message": commit.message,
                "created_at": commit.created_at.isoformat() if commit.created_at else None,
                "parent_commit_id": (
                    str(commit.parent_commit_id) if commit.parent_commit_id else None
                ),
                "promotes": len(entries) + hidden,
                **({"hidden": hidden} if hidden else {}),
            },
            "entries": [
                {
                    "kind": entry.resource_kind,
                    "name": name_preview(entry.display_name),
                    "resource_id": str(entry.resource_id),
                    "change_type": entry.change_type,
                }
                for entry in window
            ],
            "entry_page": page_envelope(total=len(entries), offset=offset, returned=len(window)),
        }

    def _apply_revert(
        self,
        session,
        *,
        branch: ProjectBranch,
        tool_input: dict[str, Any],
    ) -> dict[str, Any]:
        message = str(tool_input.get("message") or "").strip()
        if not message:
            raise ValueError("message is required")
        raw_commit_id = tool_input.get("commit_id")
        commit: ProjectBranchCommit | None = None
        changes: list[ProjectBranchChange] | None = None
        if raw_commit_id:
            try:
                commit_id = uuid.UUID(str(raw_commit_id))
            except ValueError as exc:
                raise ValueError("commit_id must be a UUID") from exc
            commit = session.get(ProjectBranchCommit, commit_id)
            if commit is None or commit.branch_id != branch.id:
                raise ValueError("branch commit not found")
            if branch_access(session, branch).visible(list_commit_entries(session, commit))[1]:
                raise ValueError(
                    "this commit changes records you cannot open; revert the changes "
                    "you can see by change_ids instead"
                )
        else:
            changes = self._resolve_changes(
                session,
                branch=branch,
                tool_input=tool_input,
                verb="revert",
                selector_hint=", or commit_id",
            )
        outcome = revert_committed_changes(
            session,
            branch=branch,
            actor_id=self._user_id,
            message=message,
            changes=changes,
            commit=commit,
        )
        new_commit = outcome["commit"]
        return {
            "commit_id": str(new_commit.id),
            "reverted": [name_preview(name) for name in outcome["reverted"]],
            "already_absent": outcome["already_absent"],
            "promotes": outcome["promotes"],
        }

    def _change_page(
        self,
        session,
        *,
        branch: ProjectBranch,
        tool_input: dict[str, Any],
        filters: dict[str, Any],
        reserved_chars: int,
    ) -> dict[str, Any]:
        limit, offset = _page_window(tool_input, _DEFAULT_CHANGE_PAGE)
        return change_page(
            session,
            branch=branch,
            filters=filters,
            limit=limit,
            offset=offset,
            include_summaries=bool(tool_input.get("include_summaries")),
            reserved_chars=reserved_chars,
        )

    def _control_asset_graph_run(
        self,
        session,
        *,
        run_id: uuid.UUID,
        cancel: bool,
    ) -> dict[str, Any]:
        branch_id = current_project_branch_id()
        execution = session.exec(
            select(AssetGraphExecution)
            .where(col(AssetGraphExecution.id) == run_id)
            .where(owned_by_clause(AssetGraphExecution, branch_id))
            .where(AssetGraphExecution.asset_key == "network_graph_projection")
            .where(AssetGraphExecution.partition_key == str(self._project_id))
            .execution_options(include_all_project_branches=True)
        ).first()
        if execution is None:
            return {"ok": False, "error": "Project branch run not found."}
        if cancel:
            try:
                self._require_branch_write(session)
            except (ValueError, TypeError) as exc:
                return {"ok": False, "error": str(exc)}
            if execution.status in {
                AssetGraphExecutionStatus.QUEUED,
                AssetGraphExecutionStatus.RUNNING,
            }:
                execution.status = AssetGraphExecutionStatus.CANCELLED
                execution.last_finished_at = datetime.now(timezone.utc)
                execution.last_error = "cancelled by operator"
                session.add(execution)
                session.commit()
                session.refresh(execution)
        return {
            "ok": True,
            "run": {
                "id": str(execution.id),
                "kind": "asset_graph",
                "action": "recompute_network_graph_projection",
                "status": execution.status,
                "stage": execution.asset_key,
                "progress": {
                    "attempts": execution.attempts,
                    "max_attempts": execution.max_attempts,
                },
                "report": None,
                "error": execution.last_error,
            },
        }

    def _create_and_checkout_branch(self, tool_input: dict[str, Any]) -> dict[str, Any]:
        """Atomically implement the equivalent of ``git switch -c``."""

        if current_project_branch_id() is not None:
            return {
                "ok": False,
                "error": "A feature branch is already checked out.",
            }
        name = str(tool_input.get("name") or "").strip()
        if not name:
            return {"ok": False, "error": "name is required"}
        with self._session_factory() as session:
            try:
                self._require_branch_write(session)
            except (ValueError, TypeError) as exc:
                return {"ok": False, "error": str(exc)}
            context = self._invocation_context
            if context is None or context.conversation_id is None:
                return {
                    "ok": False,
                    "error": "Branch checkout requires an active agent conversation.",
                }
            project = session.get(Project, self._project_id)
            conversation = session.get(Conversation, context.conversation_id)
            if (
                project is None
                or conversation is None
                or conversation.project_id != self._project_id
                or conversation.user_id != self._user_id
                or not is_main_owned(conversation)
            ):
                return {
                    "ok": False,
                    "error": "The active Main conversation cannot be checked out.",
                }
            try:
                branch = create_project_branch(
                    session,
                    project=project,
                    name=name,
                    actor_id=self._user_id,
                    description="Created and checked out by the Lodge agent.",
                )
                session.info["agent_checkout_rebind_target"] = branch.id
                self._bind_conversation(session, conversation, branch.id)
                session.commit()
                session.refresh(branch)
            except IntegrityError:
                session.rollback()
                return {
                    "ok": False,
                    "error": f"An active project branch named {name!r} already exists.",
                }
            except (ValueError, TypeError) as exc:
                session.rollback()
                return {"ok": False, "error": str(exc)}
            finally:
                session.info.pop("agent_checkout_rebind_target", None)

        pin_project_branch(branch.id)
        return provenance_marker(
            {
                "ok": True,
                "branch": {
                    "id": str(branch.id),
                    "name": branch.name,
                    "status": branch.status,
                    "is_main": False,
                },
                "checked_out": True,
                "ui_refresh_required": True,
                "project_id": str(self._project_id),
                "conversation_id": str(context.conversation_id),
                "ready": True,
                "changes": [],
            },
            records=1,
        )

    @staticmethod
    def _bind_conversation(
        session, conversation: Conversation, branch_id: uuid.UUID | None
    ) -> None:
        """Move a conversation and everything it carries to one branch, or to Main."""

        conversation.project_branch_id = branch_id
        session.add(conversation)
        for model in (ConversationAgentGoal, ConversationWorkspaceTab, Message):
            rows = session.exec(
                select(model)
                .where(model.conversation_id == conversation.id)
                .execution_options(include_all_project_branches=True)
            ).all()
            for row in rows:
                row.project_branch_id = branch_id
                session.add(row)

    def _switch_to_main(self) -> dict[str, Any]:
        """The equivalent of ``git switch main``. Work on the branch stays there."""

        context = self._invocation_context
        if context is None or context.conversation_id is None:
            return {"ok": False, "error": "Switching requires an active agent conversation."}
        # The branch being left may be merged and refuse every write.
        with selected_branch_scope(None), self._session_factory() as session:
            conversation = session.exec(
                select(Conversation)
                .where(Conversation.id == context.conversation_id)
                .execution_options(include_all_project_branches=True)
            ).one_or_none()
            if (
                conversation is None
                or conversation.project_id != self._project_id
                or conversation.user_id != self._user_id
            ):
                return {"ok": False, "error": "This conversation cannot be switched."}
            self._bind_conversation(session, conversation, None)
            session.commit()
        pin_project_branch(None)
        return provenance_marker(
            {
                "ok": True,
                "branch": {"id": None, "name": "Main", "status": "active", "is_main": True},
                "checked_out": True,
                "ui_refresh_required": True,
                "project_id": str(self._project_id),
                "conversation_id": str(context.conversation_id),
            },
            records=1,
        )

    def paged_collections(self) -> dict[str, PageSpec]:
        return _PAGED_COLLECTIONS

    def mutation_kind(self, tool_input: dict[str, Any]) -> str:
        action = tool_input.get("action", "inspect")
        if action == "switch_to_main":
            # Changes which branch this chat looks at, not the project.
            return permissions.SESSION
        return permissions.READ if action in _READ_ACTIONS else "project_branch"

    def preview(self, tool_input: dict[str, Any]) -> ToolPreview | None:
        action = str(tool_input.get("action", "inspect"))
        if action in _READ_ACTIONS or action == "switch_to_main":
            return None
        details = []
        if tool_input.get("name"):
            details.append(("Branch", str(tool_input["name"])))
        if tool_input.get("change_id"):
            details.append(("Change", str(tool_input["change_id"])))
        change_ids = tool_input.get("change_ids")
        if isinstance(change_ids, list) and change_ids:
            details.append(("Changes", render_value(change_ids)))
        if tool_input.get("all_matching"):
            selector = ", ".join(
                f"{key}={render_value(tool_input[key])}"
                for key in ("kinds", "states", "search")
                if tool_input.get(key)
            )
            details.append(("Changes", f"every change matching {selector or 'the whole branch'}"))
        if tool_input.get("commit_id"):
            details.append(("Commit", str(tool_input["commit_id"])))
        if tool_input.get("branch_id"):
            details.append(("Branch", str(tool_input["branch_id"])))
        if "staged" in tool_input:
            details.append(("Staged", str(bool(tool_input["staged"]))))
        if tool_input.get("message"):
            details.append(("Message", str(tool_input["message"])))
        return ToolPreview(
            summary=f"{action.replace('_', ' ').capitalize()} the current project branch",
            subject=f"project-branch:{self._project_id}",
            details=details,
            reversible=action != "merge",
        )

    def _require_branch_write(self, session) -> None:
        try:
            verify_project_capability(
                session,
                self._project_id,
                self._auth_user or self._user_id,
                "branch.write",
                is_admin=bool(self._auth_user and self._auth_user.is_admin),
            )
        except HTTPException as exc:
            raise ValueError(
                "You do not have permission to modify this project's branches"
            ) from exc


__all__ = ["ProjectBranchTool"]
