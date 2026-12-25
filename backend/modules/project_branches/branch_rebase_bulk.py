"""Atomic, cancellable rebasing of an explicitly reviewed commit selection."""

from __future__ import annotations

import uuid
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from sqlmodel import Session, col, select

from backend.models.project_branches import ProjectBranch, ProjectBranchChange
from backend.modules.project_branches.branch_commit_bulk import latest_commit
from backend.modules.project_branches.branch_resource_integrity import NAMED_MODELS
from backend.modules.project_branches.commit_tree import commit_tree
from backend.modules.project_branches.rebase import _rebase_one, load_rebase_resources
from backend.modules.project_branches.rebase_fields import field_paths
from backend.modules.project_branches.stage_state import is_staged, stage_state_of

MAX_REBASE_CHANGES = 20_000
_BATCH_SIZE = 100


def validate_rebase_resolutions(
    change_ids: Sequence[uuid.UUID],
    resolutions: Mapping[uuid.UUID, Mapping[str, str]],
) -> None:
    if set(resolutions) - set(change_ids) or any(
        {key for key in v if not key.startswith("field:")} != {"keep", "main_fingerprint"}
        or v.get("keep") not in {"branch", "main"}
        or len(v.get("main_fingerprint", "")) != 64
        or any(c not in "0123456789abcdef" for c in v.get("main_fingerprint", ""))
        for v in resolutions.values()
    ):
        raise ValueError(
            "resolutions require a selected change, side, and reviewed Main fingerprint"
        )
    for choice in resolutions.values():
        field_paths({key[6:]: side for key, side in choice.items() if key.startswith("field:")})


def rebase_selected_changes(
    session: Session,
    *,
    branch: ProjectBranch,
    expected_commit_id: uuid.UUID,
    change_ids: Sequence[uuid.UUID],
    resolutions: Mapping[uuid.UUID, Mapping[str, str]],
    actor_id: uuid.UUID | None,
    checkpoint: Callable[[], None],
    progress: Callable[[str, int], None],
) -> dict[str, Any]:
    """Replay selected edits in the worker's existing fenced transaction.

    No intermediate commits occur: cancellation or a rejected selection rolls
    back all working-copy and ledger changes. Original commits remain immutable.
    Unresolved records are reported individually and never modified.
    """

    checkpoint()
    if (
        branch.status != "merging"
        or branch.archived_at is not None
        or not session.info.get("allow_project_branch_promotion")
    ):
        raise ValueError("rebase requires an active branch preparation run")
    ids = sorted(set(change_ids))
    if not ids or len(ids) != len(change_ids) or len(ids) > MAX_REBASE_CHANGES:
        raise ValueError(f"select 1 to {MAX_REBASE_CHANGES} distinct changes")
    validate_rebase_resolutions(ids, resolutions)
    parent = latest_commit(session, branch.id)
    if (
        parent is None
        or parent.id != expected_commit_id
        or parent.project_id != branch.project_id
        or parent.tenant_id != branch.tenant_id
    ):
        raise ValueError("the branch commit changed; review the latest commit before rebasing")

    outcomes: list[dict[str, Any]] = []
    for start in range(0, len(ids), _BATCH_SIZE):
        checkpoint()
        batch = ids[start : start + _BATCH_SIZE]
        changes = list(
            session.exec(
                select(ProjectBranchChange)
                .where(
                    ProjectBranchChange.branch_id == branch.id,
                    ProjectBranchChange.project_id == branch.project_id,
                    col(ProjectBranchChange.id).in_(batch),
                )
                .order_by(col(ProjectBranchChange.id))
            )
        )
        if len(changes) != len(batch) or any(c.tenant_id != branch.tenant_id for c in changes):
            raise ValueError("selected changes must belong to this project branch")
        if any(c.resource_id == c.logical_resource_id for c in changes):
            raise ValueError("only edits of existing Main resources can be rebased")
        stage = stage_state_of(branch)
        if any(
            is_staged(c, stage)
            or c.committed_fingerprint is None
            or c.after_fingerprint != c.committed_fingerprint
            for c in changes
        ):
            raise ValueError("selected changes have staged, uncommitted, or modified work")
        entries = dict(
            ((kind, resource), fingerprint)
            for kind, resource, fingerprint in commit_tree(
                session,
                parent,
                columns=("resource_kind", "resource_id", "fingerprint"),
                keys=[(c.resource_kind, c.resource_id) for c in changes],
            )
        )
        resources = load_rebase_resources(
            session, branch=branch, changes=changes, named_models=NAMED_MODELS
        )
        for change in changes:
            checkpoint()
            if (
                entries.get((change.resource_kind, change.resource_id))
                != change.committed_fingerprint
            ):
                raise ValueError("selected changes no longer match the committed snapshot")
            choice = resolutions.get(change.id, {})
            outcome = _rebase_one(
                session,
                branch=branch,
                change=change,
                named_models=NAMED_MODELS,
                actor_id=actor_id,
                keep=choice.get("keep"),
                expected_main_fingerprint=choice.get("main_fingerprint"),
                field_choices={
                    key[6:]: side for key, side in choice.items() if key.startswith("field:")
                },
                resources=resources.get(change.id),
            )
            outcomes.append(
                outcome.as_row()
                if outcome is not None
                else {
                    "change_id": str(change.id),
                    "kind": change.resource_kind,
                    "resource_id": str(change.resource_id),
                    "name": change.display_name,
                    "unchanged": True,
                }
            )
        session.flush()
        progress("rebasing", len(outcomes))
        # The session uses a weak identity map; no batch is retained after the
        # next iteration. Audit outcomes contain primitives, not ORM instances.
    checkpoint()
    return {"action": "rebase", "resources": outcomes, "prepared_count": len(outcomes)}
