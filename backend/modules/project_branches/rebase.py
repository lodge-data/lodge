"""Re-base branch edits onto the current state of Main.

``main_has_not_diverged`` fails when a resource this branch edited has since
changed in Main, and its message told the caller the branch "requires
rebase". No rebase existed anywhere in the backend. An agent that read that
message and tried to comply had nowhere to go, and the only escape from the
gate was reverting the edit and redoing it by hand.

What rebase means here is what it means in git: replay this branch's changes
on top of the new base. Three inputs per resource:

* **base** -- the Main values the edit started from, recorded at
  copy-on-write time (``details["base_snapshot"]``).
* **ours** -- the branch working copy, carrying the edit.
* **theirs** -- what Main says now.

Per field: if the branch left it alone, take Main's new value. If Main left
it alone, keep the branch's. If both moved it to the same value, no argument.
If both moved it *differently*, that is a genuine conflict, and it is
reported rather than resolved -- picking a side there would silently discard
somebody's work, which is the failure this whole module exists to prevent.

A "keep ours, just re-point the base" shortcut was the tempting
implementation and is wrong for exactly that reason: it would mark the
divergence resolved while throwing away every concurrent Main change.

Two situations still need a way through, and both are the caller's explicit
call rather than a guess:

* **No recorded base.** Older ledger rows lost their branch point snapshot to
  a later upsert, but the fingerprint taken at the fork lives in its own
  column and survived. When current Main still hashes to it, Main *is* the
  base and the branch point is recovered from it. When Main has moved,
  nothing distinguishes a branch edit from a Main edit, so the resource is
  refused unless the caller resolves it.
* **Resolutions.** ``git merge -X ours`` / ``-X theirs`` for one resource:
  ``keep="branch"`` keeps the branch's value for every contested field,
  ``keep="main"`` adopts Main's. Uncontested fields still merge normally.
  This is the operator choosing a side by name, recorded on the change, not
  the algorithm choosing for them.
"""

from __future__ import annotations

import copy
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, cast

from sqlmodel import Session, col, select

from backend.core.ontology.branch_fingerprint import (
    UNMERGEABLE_COLUMNS,
    branch_point_details,
    main_matches_branch_point,
    scoped_object_snapshot,
    snapshot_fingerprint,
)
from backend.core.ontology.branch_scope import remember_branch_change
from backend.core.ontology.branch_visibility import main_owned_clause
from backend.models.assets.edges import EmitterEnvelope
from backend.models.assets.provenance_operations import ORIGIN_DETERMINISTIC_SYSTEM
from backend.models.base import utcnow
from backend.models.project_branches import ProjectBranch, ProjectBranchChange
from backend.modules.assets import AssetKind
from backend.modules.project_branches.branch_change_serialization import change_fingerprint
from backend.modules.project_branches.rebase_fields import resolved_field_updates
from backend.modules.project_branches.stage_state import reset_on_write
from backend.modules.provenance.mutation_gateway import create_provenance_operation

#: The two sides a caller may name for a contested resource.
REBASE_RESOLUTIONS = frozenset({"branch", "main"})
_INLINE_REBASE_LIMIT = 1000
_GUARDED_ASSET_KINDS = frozenset(
    {
        AssetKind.APP_WORKSPACE,
        AssetKind.DOCUMENT_WORKSPACE,
        AssetKind.NETWORK_WORKSPACE,
        AssetKind.ONTOLOGY_WORKSPACE,
        AssetKind.SPREADSHEET_WORKSPACE,
        AssetKind.TRANSFORM,
        AssetKind.VIDEO,
        AssetKind.VIDEO_WORKSPACE,
    }
)


@dataclass
class RebaseOutcome:
    """What one resource's rebase did, or why it could not be done."""

    resource_kind: str
    resource_id: uuid.UUID
    display_name: str
    change_id: uuid.UUID | None = None
    #: Fields taken from Main because this branch never touched them.
    adopted: list[str] = field(default_factory=list)
    #: Fields where this branch's edit survived because Main never touched them.
    kept: list[str] = field(default_factory=list)
    #: Fields both sides changed differently. Non-empty means nothing was
    #: written for this resource.
    conflicted: list[str] = field(default_factory=list)
    reason: str | None = None
    #: The side the caller named, when that choice decided at least one field
    #: or stood in for a missing branch point.
    resolved_with: str | None = None
    #: The branch point snapshot was missing and current Main was adopted as
    #: the base because it still hashes to the fingerprint taken at the fork.
    branch_point_recovered: bool = False
    field_choices: dict[str, str] = field(default_factory=dict)

    @property
    def rebased(self) -> bool:
        return not self.conflicted and self.reason is None

    def as_row(self) -> dict[str, Any]:
        return {
            "kind": self.resource_kind,
            "resource_id": str(self.resource_id),
            "name": self.display_name,
            "change_id": str(self.change_id) if self.change_id else None,
            "rebased": self.rebased,
            **({"adopted_from_main": sorted(self.adopted)} if self.adopted else {}),
            **({"kept_from_branch": sorted(self.kept)} if self.kept else {}),
            **({"conflicted_fields": sorted(self.conflicted)} if self.conflicted else {}),
            **({"resolved_with": self.resolved_with} if self.resolved_with else {}),
            **({"branch_point_recovered": True} if self.branch_point_recovered else {}),
            **({"field_choices": self.field_choices} if self.field_choices else {}),
            **({"reason": self.reason} if self.reason else {}),
        }


def rebase_branch_edits(
    session: Session,
    *,
    branch: ProjectBranch,
    named_models: Mapping[str, tuple[type, str]],
    actor_id: uuid.UUID | None,
    resource_ids: set[uuid.UUID] | None = None,
    resolutions: Mapping[uuid.UUID, str] | None = None,
) -> list[RebaseOutcome]:
    """Replay diverged branch edits onto current Main, field by field.

    Only touches copy-on-write edits (a change whose resource differs from its
    logical Main identity). A resource created on the branch has no base to
    rebase onto and is left alone.

    ``resolutions`` maps a change id to the side that wins its contested
    fields (``"branch"`` or ``"main"``). Every id must name a copy-on-write
    change in the selected branch edits; a stray id is an error rather than a silent no-op,
    because the caller believed it resolved something.
    """

    if branch.status != "active":
        raise ValueError("only an active branch can be rebased")

    query = select(ProjectBranchChange).where(
        ProjectBranchChange.branch_id == branch.id,
        col(ProjectBranchChange.logical_resource_id) != col(ProjectBranchChange.resource_id),
    )
    if resource_ids is not None:
        query = query.where(col(ProjectBranchChange.resource_id).in_(resource_ids))
    changes = list(
        session.exec(
            query.order_by(col(ProjectBranchChange.id)).limit(_INLINE_REBASE_LIMIT + 1)
        ).all()
    )
    if len(changes) > _INLINE_REBASE_LIMIT:
        raise ValueError(
            "this selection is too large for inline rebase; use Resolve changes "
            "on the branch page to start a cancellable background rebase"
        )
    chosen = _validated_resolutions(resolutions, changes)

    outcomes: list[RebaseOutcome] = []
    for change in changes:
        outcome = _rebase_one(
            session,
            branch=branch,
            change=change,
            named_models=named_models,
            actor_id=actor_id,
            keep=chosen.get(change.id),
        )
        if outcome is not None:
            outcomes.append(outcome)
    session.flush()
    return outcomes


def _validated_resolutions(
    resolutions: Mapping[uuid.UUID, str] | None,
    changes: list[ProjectBranchChange],
) -> dict[uuid.UUID, str]:
    chosen = dict(resolutions or {})
    invalid = sorted(value for value in set(chosen.values()) if value not in REBASE_RESOLUTIONS)
    if invalid:
        raise ValueError(
            "a resolution must keep 'branch' or 'main'; got "
            + ", ".join(repr(value) for value in invalid)
        )
    unknown = set(chosen) - {change.id for change in changes}
    if unknown:
        examples = ", ".join(str(value) for value in sorted(unknown, key=str)[:5])
        raise ValueError(
            f"resolutions name changes that are not copy-on-write edits on this branch: {examples}"
        )
    return chosen


# Columns that record THAT a row was retired, not what it says. Two sides
# setting one independently agree; every other column is content, where two
# different values are a real disagreement.
_RETIREMENT_COLUMNS = frozenset({"archived_at", "deleted_at"})


def _both_retired(column: str, our_value: Any, their_value: Any) -> bool:
    """Both sides retired the row, differing only in when they said so."""

    return column in _RETIREMENT_COLUMNS and our_value is not None and their_value is not None


def _main_at_branch_point(main_fingerprint: str, change: ProjectBranchChange) -> bool:
    """Main still hashes to the fingerprint copy-on-write took at the fork.

    ``before_fingerprint`` is its own column, so it survived the upserts that
    replaced ``details``. Equality is exact evidence that Main is the row the
    edit started from; no clock is involved.
    """

    return bool(change.before_fingerprint) and main_fingerprint == change.before_fingerprint


def _refused(change: ProjectBranchChange, reason: str) -> RebaseOutcome:
    return RebaseOutcome(
        resource_kind=change.resource_kind,
        resource_id=change.resource_id,
        display_name=change.display_name,
        change_id=change.id,
        reason=reason,
    )


def load_rebase_resources(
    session: Session,
    *,
    branch: ProjectBranch,
    changes: Sequence[ProjectBranchChange],
    named_models: Mapping[str, tuple[type, str]],
) -> dict[uuid.UUID, tuple[Any, Any]]:
    """Read exact Main/working pairs with two queries per resource kind."""

    pairs: dict[uuid.UUID, tuple[Any, Any]] = {}
    for kind in sorted({change.resource_kind for change in changes}):
        spec = named_models.get(kind)
        if spec is None:
            continue
        model, _ = spec
        scoped = cast(Any, model)
        selected = [change for change in changes if change.resource_kind == kind]
        main = {
            row.id: row
            for row in session.exec(
                select(scoped)
                .where(col(scoped.id).in_([c.logical_resource_id for c in selected]))
                .where(main_owned_clause(scoped))
                .where(col(scoped.project_id) == branch.project_id)
                .execution_options(include_all_project_branches=True)
            )
        }
        working = {
            row.id: row
            for row in session.exec(
                select(scoped)
                .where(col(scoped.id).in_([c.resource_id for c in selected]))
                .where(col(scoped.project_branch_id) == branch.id)
                .where(col(scoped.project_id) == branch.project_id)
                .execution_options(include_all_project_branches=True)
            )
        }
        pairs.update(
            {c.id: (main.get(c.logical_resource_id), working.get(c.resource_id)) for c in selected}
        )
    return pairs


def _rebase_one(
    session: Session,
    *,
    branch: ProjectBranch,
    change: ProjectBranchChange,
    named_models: Mapping[str, tuple[type, str]],
    actor_id: uuid.UUID | None,
    keep: str | None,
    expected_main_fingerprint: str | None = None,
    resources: tuple[Any, Any] | None = None,
    field_choices: Mapping[str, str] | None = None,
) -> RebaseOutcome | None:
    if field_choices and (keep not in REBASE_RESOLUTIONS or expected_main_fingerprint is None):
        return _refused(
            change, "field choices require an explicit side and reviewed Main fingerprint"
        )
    if field_choices and change.change_type == "deleted":
        return _refused(
            change, "field choices cannot resolve a deleted resource; revert it instead"
        )
    spec = named_models.get(change.resource_kind)
    if spec is None:
        return _refused(change, "unsupported copy-on-write resource kind")
    main, working = (
        resources
        if resources is not None
        else load_rebase_resources(
            session, branch=branch, changes=[change], named_models=named_models
        )[change.id]
    )
    if working is None:
        return _refused(change, "the branch working copy no longer exists")
    if main is None:
        return _refused(change, "the Main resource this edit was branched from no longer exists")
    if keep == "main" and change.change_type == "deleted":
        # The branch's whole edit is "this row goes away". Keeping Main's
        # version is not a field choice, it is withdrawing the delete, and
        # revert is the operation that records that honestly.
        return _refused(
            change,
            "this branch deleted the resource; keeping Main's version withdraws the "
            "delete, so revert this change instead of resolving it",
        )

    details = change.details or {}
    base = details.get("base_snapshot")
    main_now = scoped_object_snapshot(main)
    main_fingerprint = snapshot_fingerprint(main_now)
    if expected_main_fingerprint is not None and main_fingerprint != expected_main_fingerprint:
        return _refused(change, "Main changed after review; review this resolution again")
    outcome = RebaseOutcome(
        resource_kind=change.resource_kind,
        resource_id=change.resource_id,
        display_name=change.display_name,
        change_id=change.id,
    )
    if isinstance(base, dict):
        if not field_choices and main_matches_branch_point(main_now, details):
            # Main has not moved, or only a rerun restamped its run provenance,
            # which the merge resolves three-way; nothing to rebase.
            return None
        ours = scoped_object_snapshot(working)
    else:
        # The branch point snapshot was not kept. Without it nothing
        # distinguishes a branch edit from a Main edit, so the only honest
        # answers are: Main demonstrably still is the base, or the caller
        # names the side that wins.
        ours = scoped_object_snapshot(working)
        if keep == "branch":
            base, outcome.resolved_with = main_now, "branch"
        elif keep == "main":
            base, outcome.resolved_with = ours, "main"
        elif _main_at_branch_point(main_fingerprint, change):
            base, outcome.branch_point_recovered = main_now, True
        else:
            return _refused(
                change,
                "this edit's branch point was not recorded and Main no longer matches "
                "the fork, so it cannot be replayed; rebase again with a resolution "
                "keeping 'branch' or 'main' for this change, or revert it",
            )

    contested = False
    updates: dict[str, Any] = {}
    for column in sorted(set(base) | set(ours) | set(main_now)):
        # Identity and scope columns are never merged. Identity because the
        # two rows are different copies by construction; scope because
        # tenant_id and project_id decide *who the row belongs to*, and a
        # field-by-field replay that treated them as content would happily
        # adopt the other side's value. These are equal in every legitimate
        # pair, so skipping them costs nothing and removes the possibility
        # that a merge bug becomes a cross-tenant write.
        if column in UNMERGEABLE_COLUMNS:
            continue
        base_value = base.get(column)
        our_value = ours.get(column)
        their_value = main_now.get(column)
        if our_value == their_value:
            continue
        branch_changed = our_value != base_value
        main_changed = their_value != base_value
        if branch_changed and main_changed and _both_retired(column, our_value, their_value):
            # Both sides retired the row. The timestamps differ because they
            # were stamped independently, but "archived at 10:01" and "archived
            # at 10:04" are not competing claims about content -- they are the
            # same decision made twice, and reporting them as a conflict blocks
            # the branch on an argument nobody is having. This is the common
            # case for most kinds, not a corner: archiving is what forks the
            # row in the first place (``modules/assets/lifecycle.py``), so a
            # branch that deleted an asset Main also deleted would otherwise be
            # unmergeable with nothing to resolve.
            outcome.kept.append(column)
        elif branch_changed and main_changed:
            contested = True
            if keep == "branch":
                outcome.kept.append(column)
            elif keep == "main":
                updates[column] = copy.deepcopy(getattr(main, column))
                outcome.adopted.append(column)
            else:
                outcome.conflicted.append(column)
        elif main_changed:
            # Deep-copied for the same reason ``copy_on_write`` copies on the
            # way in: a JSONB column adopted by reference leaves the branch
            # working copy and the Main row sharing one dict in the identity
            # map, so a later in-place edit of a nested key on the branch
            # writes straight into Main. ``settings_json`` on a workspace is
            # exactly that shape and is the whole payload of the row.
            updates[column] = copy.deepcopy(getattr(main, column))
            outcome.adopted.append(column)
        else:
            outcome.kept.append(column)

    if outcome.conflicted:
        # Nothing is written: a partial rebase would leave the working copy in
        # a state that is neither the branch's nor Main's.
        return outcome
    if contested and keep is not None:
        outcome.resolved_with = keep

    if field_choices:
        committed_content = (
            details.get("row_fingerprint")
            if change.resource_kind in {"entity_type", "relationship_type"}
            else change.committed_fingerprint
        )
        if snapshot_fingerprint(ours) != committed_content:
            return _refused(change, "the branch working copy changed after commit; review it again")
        try:
            updates = resolved_field_updates(
                working=working,
                main=main,
                columns=set(ours),
                updates=updates,
                choices=field_choices,
            )
        except ValueError as exc:
            return _refused(change, str(exc))
        outcome.field_choices = dict(field_choices)

    # This exact ledger row was selected and scoped by the caller. Mark the
    # resource before flushing so automatic change tracking cannot replace the
    # explicit rebase evidence with a generic write marker.
    remember_branch_change(session, change.resource_kind, change.resource_id)
    if updates and change.resource_kind in _GUARDED_ASSET_KINDS:
        create_provenance_operation(
            session,
            target_kind=AssetKind(change.resource_kind),
            target_id=working.id,
            project_id=branch.project_id,
            tenant_id=branch.tenant_id,
            operation_type="branch_rebase",
            origin_class=ORIGIN_DETERMINISTIC_SYSTEM,
            emitter=EmitterEnvelope(user_id=actor_id, tool_name="project_branch_rebase"),
            metadata_json={"branch_id": str(branch.id), "change_id": str(change.id)},
        )
    for column, value in updates.items():
        setattr(working, column, value)
    session.add(working)
    session.flush()

    # Re-point the branch point at what was actually replayed onto, and refresh
    # the ledger so the change's fingerprint matches the rebased working copy.
    change.details = {
        **details,
        **branch_point_details(main_now),
        "rebased_onto_main": True,
        **({"resolved_with": outcome.resolved_with} if outcome.resolved_with else {}),
        **({"branch_point_recovered": True} if outcome.branch_point_recovered else {}),
        "rebased_by": str(actor_id) if actor_id else None,
        "field_choices": outcome.field_choices,
        **(
            {"row_fingerprint": snapshot_fingerprint(scoped_object_snapshot(working))}
            if change.resource_kind in {"entity_type", "relationship_type"}
            else {}
        ),
    }
    change.after_fingerprint = change_fingerprint(change.details, change_type=change.change_type)
    reset_on_write(change)
    change.updated_at = utcnow()
    session.add(change)
    return outcome


__all__ = ["REBASE_RESOLUTIONS", "RebaseOutcome", "rebase_branch_edits"]
