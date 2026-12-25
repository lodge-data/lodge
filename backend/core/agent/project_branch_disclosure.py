"""What the branch tool may tell the agent about a branch's changes.

The agent reads as the person who started it, and putting a record into a tool
result is the ``agent`` operation. A branch change whose record that person may
not open, or that a rule withholds from agents, is never named: lists skip it
and say how many they skipped, a lookup by id answers as if it did not exist,
and a name search neither returns nor counts it. Run reports and check details
name records, so they are withheld unless every changed record is disclosable.
"""

from __future__ import annotations

from contextlib import closing
from itertools import islice
from typing import Any

from sqlmodel import Session

from backend.core.agent.agent_disclosure import AGENT_OPERATION
from backend.core.agent.loop.messages import TOOL_RESULT_HISTORY_CHARS
from backend.core.agent.loop.model_payload import page_envelope, serialized_bytes
from backend.models.project_branches import ProjectBranch, ProjectBranchMergeRun
from backend.modules.project_branches.branch_change_queries import branch_changes_query
from backend.modules.project_branches.branch_checks import INLINE_BRANCH_CHECKS_MAX_ROWS
from backend.modules.project_branches.branch_conflicts import BranchConflict
from backend.modules.project_branches.branches import (
    count_branch_changes_capped,
    list_branch_changes,
    summarize_branch_changes,
)
from backend.modules.project_branches.review_access import ChangeAccess
from backend.modules.project_branches.stage_state import load_stage_state, staging_view

WITHHELD = "Withheld: this branch changes records you cannot open."
SUMMARY_PREVIEW_CHARS = 160
# Display names are stored up to 512 chars, so the page carries a preview plus
# the id -- the id is what staging and revert actually need, and ``show``
# returns the untruncated name for any one change.
_NAME_PREVIEW_CHARS = 120
# Leave headroom for the JSON envelope and for fields added later.
HISTORY_BOUND_UTILISATION = 0.9


def branch_access(session: Session, branch: ProjectBranch) -> ChangeAccess:
    return ChangeAccess(session, branch, AGENT_OPERATION)


def preview(value: str, limit: int) -> str:
    return value if len(value) <= limit else value[:limit] + "..."


def name_preview(value: str) -> str:
    return preview(value, _NAME_PREVIEW_CHARS)


def disclosed_checks(checks: dict[str, Any], access: ChangeAccess) -> dict[str, Any]:
    """Branch checks with every record-naming detail withheld when needed."""

    if access.every_change_readable():
        return checks
    return {
        **checks,
        "checks": [
            {
                "name": check.get("name"),
                "status": check.get("status"),
                "detail": WITHHELD,
                **({"count": check["count"]} if "count" in check else {}),
            }
            for check in checks.get("checks", [])
        ],
        "details_withheld": True,
    }


def run_payload(session: Session, run: ProjectBranchMergeRun) -> dict[str, Any]:
    """A branch run for the agent; its report and error only when fully disclosable."""

    payload: dict[str, Any] = {
        "id": str(run.id),
        "action": run.action,
        "status": run.status,
        "stage": run.stage,
        "progress": run.progress,
        "report": run.report,
        "error": run.error,
    }
    branch = session.get(ProjectBranch, run.branch_id)
    if branch is None or branch_access(session, branch).withholds(run):
        payload.update(report={}, error=None, details_withheld=True)
    return payload


def visible_conflicts(
    conflicts: list[BranchConflict], access: ChangeAccess
) -> tuple[list[BranchConflict], int]:
    """Conflicts on records the agent may disclose, and how many were hidden."""

    refused = access.hidden_resources((item.resource_kind, item.resource_id) for item in conflicts)
    shown = [item for item in conflicts if (item.resource_kind, item.resource_id) not in refused]
    return shown, len(conflicts) - len(shown)


def change_page(
    session: Session,
    *,
    branch: ProjectBranch,
    filters: dict[str, Any],
    limit: int,
    offset: int,
    include_summaries: bool,
    reserved_chars: int,
) -> dict[str, Any]:
    """One page of the branch's changes, the agent's ``git status``."""

    access = branch_access(session, branch)
    # Bounded probe FIRST: the grouped summary and the full count each
    # walk every change row, seconds apiece on a large branch while a
    # materialization is writing — this
    # method runs on every tool call, so past the inline bound the
    # envelope reports a stated lower bound instead of scanning.
    probe = count_branch_changes_capped(session, branch, cap=INLINE_BRANCH_CHECKS_MAX_ROWS)
    oversized = probe > INLINE_BRANCH_CHECKS_MAX_ROWS
    summary: dict[str, Any]
    if oversized:
        summary = {
            "total": probe,
            "total_is_lower_bound": True,
            "by_state": {},
            "by_kind": {},
            "note": (
                "branch exceeds the inline summary bound of "
                f"{INLINE_BRANCH_CHECKS_MAX_ROWS:,} changes; per-state and "
                "per-kind counts are computed during merge"
            ),
        }
    else:
        summary = summarize_branch_changes(session, branch)
    hidden: int | None
    matched_is_lower_bound = False
    if filters.get("search") and not access.cleared:
        # A name search counts and pages only disclosable matches: a count or
        # page size that included hidden matches would reveal hidden names.
        # The count is capped like every other count here.
        bound = max(INLINE_BRANCH_CHECKS_MAX_ROWS, offset + limit)
        with closing(access.readable(branch_changes_query(session, branch, **filters))) as found:
            readable = list(islice(found, bound + 1))
        matched_is_lower_bound = len(readable) > bound
        matched, rows, hidden = min(len(readable), bound), readable[offset : offset + limit], None
        scanned = rows
    else:
        # Unfiltered, the whole-branch total IS the match count; only a narrowed
        # page needs its own scan. Filtered counts are capped for the same
        # reason the unfiltered probe is: a states filter compares the two
        # fingerprint columns (no index covers that), so an uncapped filtered
        # count is the same 13-second walk this method exists to avoid.
        if any(filters.values()):
            matched = count_branch_changes_capped(
                session, branch, cap=INLINE_BRANCH_CHECKS_MAX_ROWS, **filters
            )
            matched_is_lower_bound = matched > INLINE_BRANCH_CHECKS_MAX_ROWS
        else:
            matched = int(summary["total"])
            matched_is_lower_bound = bool(summary.get("total_is_lower_bound"))
        # Offsets count ledger rows here, hidden ones included, so pages stay stable.
        scanned = list_branch_changes(session, branch, limit=limit, offset=offset, **filters)
        rows, hidden = access.visible(scanned)
    stage = load_stage_state(session, branch.id)
    entries = [
        {
            "id": str(change.id),
            "kind": change.resource_kind,
            "name": name_preview(change.display_name),
            "change_type": change.change_type,
            **{key: staging_view(change, stage)[key] for key in ("state", "staged")},
            **(
                {"summary": preview(change.summary, SUMMARY_PREVIEW_CHARS)}
                if include_summaries and change.summary
                else {}
            ),
        }
        for change in rows
    ]
    # A fixed entry count cannot promise the page fits: the rest of the
    # result (branch checks and their examples) varies per call, so the
    # space left for changes is only knowable here. Fill to what actually
    # remains, keeping at least one entry so paging always advances.
    budget = int(HISTORY_BOUND_UTILISATION * TOOL_RESULT_HISTORY_CHARS) - reserved_chars
    budget -= serialized_bytes({"change_summary": summary})
    kept: list[dict[str, Any]] = []
    used = 0
    for entry in entries:
        size = serialized_bytes(entry) + 1
        if kept and used + size > budget:
            break
        kept.append(entry)
        used += size
    # How far this page advanced through the rows it paged over.
    consumed = len(scanned) if len(kept) == len(rows) else scanned.index(rows[len(kept) - 1]) + 1
    page = {
        **page_envelope(total=matched, offset=offset, returned=consumed),
        "filters": {key: value for key, value in filters.items() if value},
    }
    if hidden:
        # Counted, never named: these rows change records this person may not open.
        page["hidden"] = hidden
    if matched_is_lower_bound:
        # A capped total — filtered or not — is a stated lower bound, so
        # paging must keep advancing as long as pages come back full;
        # trusting it would stop enumeration at the bound and read as
        # "that is everything".
        page["total_is_lower_bound"] = True
        if kept and len(kept) == len(entries) and len(scanned) == limit:
            page["next_offset"] = offset + consumed
    if len(kept) < len(entries):
        # Say so rather than letting the caller read a short page as "that
        # is all there is at this limit".
        page["shortened_to_fit"] = True
    return {"changes": kept, "change_page": page, "change_summary": summary}


__all__ = [
    "HISTORY_BOUND_UTILISATION",
    "SUMMARY_PREVIEW_CHARS",
    "WITHHELD",
    "branch_access",
    "change_page",
    "disclosed_checks",
    "name_preview",
    "preview",
    "run_payload",
    "visible_conflicts",
]
