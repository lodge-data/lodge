"""Promote branch rows a merge left behind because they were never change-tracked.

Before the write guard derived its tracked tables from ``NAMED_MODELS``, a
glossary term, report or operation type created in a branch wrote no ledger
row. No commit could carry it, so merge never promoted it: on a branch that
joined Main by membership it kept the branch label and stayed hidden from Main.
Reviews of a site model's frame transforms were left behind the same way when
the merge promoted the transforms themselves.

For every merged branch this finds those rows -- branch-labelled, with no
ledger row, so no one ever chose to leave them out of a commit -- and promotes
each exactly as ``promote_change`` would promote a committed creation, bound to
the same ``branch_merge`` provenance operation the merge writes. A row whose
name Main has taken since (the merge readiness name rule, or a unique index) is
reported and left alone.

Dry run by default, in a read-only transaction; ``--apply`` writes, one
transaction per branch.

Usage:
    uv run python -m backend.scripts.repairs.repair_hidden_branch_rows
    uv run python -m backend.scripts.repairs.repair_hidden_branch_rows --branch-id <uuid> --apply
"""

from __future__ import annotations

import argparse
import sys
import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import exists, text, update
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import project_branch_scope
from backend.core.ontology.branch_visibility import is_main_owned
from backend.models.automation import WorkflowAgentTask
from backend.models.documents.reports import Report
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.glossary_terms import GlossaryTerm
from backend.models.knowledge.ontology_operations import OntologyOperationTypeDefinition
from backend.models.knowledge.relationship_type_definitions import RelationshipTypeDefinition
from backend.models.knowledge.site_models import SpatialFrameTransform
from backend.models.knowledge.spatial_transform_reviews import SpatialFrameTransformReview
from backend.models.project_branches import (
    ProjectBranch,
    ProjectBranchChange,
    ProjectBranchCommit,
    ProjectBranchMergeRun,
)
from backend.modules.project_branches.branch_conflicts import name_conflicts
from backend.modules.project_branches.branch_resource_integrity import NAME_UNIQUE_MODELS
from backend.modules.project_branches.merge_entries import MergeCommitEntry
from backend.modules.project_branches.merge_events import emit_main_merge_event
from backend.modules.project_branches.merge_provenance import bind_branch_merge_write_provenance
from backend.modules.project_branches.merge_resources import promote_change

#: Kinds this script promotes, with their row model and name column.
REPAIRED: dict[str, tuple[Any, str]] = {
    "glossary_term": (GlossaryTerm, "term"),
    "report": (Report, "title"),
    "ontology_operation": (OntologyOperationTypeDefinition, "display_name"),
}
#: Kinds the same bug could hide but whose services recorded changes
#: explicitly. Counted so a gap is visible; promoting them is a separate call.
COUNTED_ONLY: dict[str, Any] = {
    "entity_type": EntityTypeDefinition,
    "relationship_type": RelationshipTypeDefinition,
    "agent_task": WorkflowAgentTask,
}
REVIEW_KIND = "spatial_frame_transform_review"


@dataclass
class PlannedRow:
    kind: str
    resource_id: uuid.UUID
    name: str
    skip_reason: str | None = None
    applied: bool = False


def merged_branches(session: Session, branch_id: uuid.UUID | None = None) -> list[ProjectBranch]:
    query = select(ProjectBranch).where(col(ProjectBranch.merged_at).is_not(None))
    if branch_id is not None:
        query = query.where(ProjectBranch.id == branch_id)
    return list(
        session.exec(query.order_by(col(ProjectBranch.project_id), col(ProjectBranch.merged_at)))
    )


def _untracked(session: Session, branch: ProjectBranch, model: Any) -> list[Any]:
    """Rows still labelled with the branch that no ledger row ever named."""

    ledgered = exists().where(
        col(ProjectBranchChange.branch_id) == branch.id,
        col(ProjectBranchChange.resource_id) == model.id,
    )
    return list(
        session.exec(
            select(model)
            .where(model.project_branch_id == branch.id)
            .where(~ledgered)
            .order_by(model.id)
            .execution_options(include_all_project_branches=True)
        )
    )


def _parent_first(terms: list[GlossaryTerm]) -> list[GlossaryTerm]:
    """Order glossary terms so a promoted parent precedes its children."""

    by_id = {term.id: term for term in terms}
    ordered: list[GlossaryTerm] = []
    placed: set[uuid.UUID] = set()

    def place(term: GlossaryTerm, trail: set[uuid.UUID]) -> None:
        if term.id in placed or term.id in trail:
            return
        parent = by_id.get(term.parent_id) if term.parent_id else None
        if parent is not None:
            place(parent, trail | {term.id})
        placed.add(term.id)
        ordered.append(term)

    for term in terms:
        place(term, set())
    return ordered


def plan_branch(session: Session, branch: ProjectBranch) -> list[PlannedRow]:
    """Every hidden row of ``branch`` and whether it can be promoted."""

    plan: list[PlannedRow] = []
    for kind, (model, name_column) in REPAIRED.items():
        rows = _untracked(session, branch, model)
        if kind == "glossary_term":
            rows = _parent_first(rows)
        entries = [
            MergeCommitEntry(
                id=uuid.uuid4(),
                resource_kind=kind,
                resource_id=row.id,
                logical_resource_id=row.id,
                display_name=str(getattr(row, name_column)),
                change_type="created",
                fingerprint="",
            )
            for row in rows
        ]
        # The readiness name rule reads the branch rows, so it runs in the
        # branch's scope as it does at merge.
        with project_branch_scope(branch.id):
            conflicts = name_conflicts(session, branch, entries, NAME_UNIQUE_MODELS)
        taken = {conflict.resource_id: conflict.detail for conflict in conflicts}
        promoted = {row.id for row in rows if row.id not in taken}
        for row, entry in zip(rows, entries, strict=True):
            reason = taken.get(row.id)
            parent_id = getattr(row, "parent_id", None)
            if reason is None and parent_id is not None and parent_id not in promoted:
                parent = session.get(GlossaryTerm, parent_id)
                if parent is None or not is_main_owned(parent):
                    reason = "its parent term is not on Main"
                    promoted.discard(row.id)
            plan.append(PlannedRow(kind, row.id, entry.display_name, reason))
    for review in _promotable_reviews(session, branch):
        plan.append(PlannedRow(REVIEW_KIND, review.id, review.decision))
    return plan


def _promotable_reviews(
    session: Session, branch: ProjectBranch
) -> list[SpatialFrameTransformReview]:
    """Branch reviews of transforms whose branch-created site model merged."""

    created_site_models = select(ProjectBranchChange.resource_id).where(
        ProjectBranchChange.branch_id == branch.id,
        ProjectBranchChange.resource_kind == "site_model",
        ProjectBranchChange.resource_id == ProjectBranchChange.logical_resource_id,
    )
    return list(
        session.exec(
            select(SpatialFrameTransformReview)
            .join(
                SpatialFrameTransform,
                col(SpatialFrameTransform.id) == SpatialFrameTransformReview.transform_id,
            )
            .where(SpatialFrameTransformReview.project_branch_id == branch.id)
            .where(col(SpatialFrameTransform.project_branch_id).is_(None))
            .where(col(SpatialFrameTransformReview.site_model_id).in_(created_site_models))
            .order_by(col(SpatialFrameTransformReview.id))
            .execution_options(include_all_project_branches=True)
        )
    )


def counted_only(session: Session, branch: ProjectBranch) -> dict[str, int]:
    counts = {kind: len(_untracked(session, branch, model)) for kind, model in COUNTED_ONLY.items()}
    return {kind: count for kind, count in counts.items() if count}


def _merge_audit(
    session: Session, branch: ProjectBranch
) -> tuple[ProjectBranchMergeRun, ProjectBranchCommit] | None:
    """The merge run and commit this branch's promotion is attributed to."""

    for run in session.exec(
        select(ProjectBranchMergeRun)
        .where(ProjectBranchMergeRun.branch_id == branch.id)
        .where(ProjectBranchMergeRun.action == "merge")
        .where(ProjectBranchMergeRun.status == "succeeded")
        .order_by(col(ProjectBranchMergeRun.completed_at).desc())
    ):
        try:
            commit_id = uuid.UUID(str((run.report or {}).get("commit_id")))
        except ValueError:
            continue
        commit = session.get(ProjectBranchCommit, commit_id)
        if commit is not None:
            return run, commit
    return None


def apply_plan(session: Session, branch: ProjectBranch, plan: list[PlannedRow]) -> None:
    """Promote every unskipped planned row; the caller commits."""

    audit = _merge_audit(session, branch)
    if audit is None:
        for item in plan:
            item.skip_reason = item.skip_reason or "the branch has no succeeded merge run"
        return
    run, commit = audit
    previous = session.info.get("allow_project_branch_promotion")
    session.info["allow_project_branch_promotion"] = True
    try:
        with project_branch_scope(branch.id):
            for item in plan:
                if item.skip_reason is None:
                    _apply_one(session, branch, run, commit, item)
    finally:
        if previous is None:
            session.info.pop("allow_project_branch_promotion", None)
        else:
            session.info["allow_project_branch_promotion"] = previous


def _apply_one(
    session: Session,
    branch: ProjectBranch,
    run: ProjectBranchMergeRun,
    commit: ProjectBranchCommit,
    item: PlannedRow,
) -> None:
    if item.kind == REVIEW_KIND:
        session.exec(  # type: ignore[call-overload]
            update(SpatialFrameTransformReview)
            .where(col(SpatialFrameTransformReview.id) == item.resource_id)
            .where(col(SpatialFrameTransformReview.project_branch_id) == branch.id)
            .values(project_branch_id=None)
        )
        item.applied = True
        return
    change = MergeCommitEntry(
        id=uuid.uuid4(),
        resource_kind=item.kind,
        resource_id=item.resource_id,
        logical_resource_id=item.resource_id,
        display_name=item.name,
        change_type="created",
        fingerprint="",
    )
    savepoint = session.begin_nested()
    try:
        operation = bind_branch_merge_write_provenance(
            session,
            branch=branch,
            run=run,
            commit=commit,
            resource_kind=item.kind,
            resource_id=item.resource_id,
        )
        operation.metadata_json = {**operation.metadata_json, "repair": "untracked_branch_row"}
        promote_change(session, branch, change)
        emit_main_merge_event(session, branch, run, commit, change)
        session.flush()
    except (IntegrityError, ValueError) as exc:
        savepoint.rollback()
        cause = exc.orig if isinstance(exc, IntegrityError) else exc
        item.skip_reason = f"promotion refused: {str(cause).splitlines()[0][:200]}"
        return
    savepoint.commit()
    item.applied = True


def _print_branch(branch: ProjectBranch, plan: list[PlannedRow], counted: dict[str, int]) -> None:
    print(
        f"project {branch.project_id} branch {branch.id} {branch.name!r} "
        f"merged_at {branch.merged_at:%Y-%m-%d %H:%M}Z"
    )
    for item in plan:
        if item.skip_reason is not None:
            verdict = f"skip ({item.skip_reason})"
        else:
            verdict = "promoted" if item.applied else "would promote"
        print(f"  {verdict}: {item.kind} {item.resource_id} {item.name!r}")
    for kind, count in counted.items():
        print(f"  not repaired here: {count} untracked {kind} row(s)")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="write the promotions")
    parser.add_argument("--branch-id", type=uuid.UUID, default=None)
    parser.add_argument("--statement-timeout-ms", type=int, default=60_000)
    args = parser.parse_args(argv)

    from backend.scripts.ontology.ontology_cli_db import create_ontology_cli_engine

    def begin() -> None:
        # Every transaction is bounded; a dry run is read-only from its first
        # statement.
        if not args.apply:
            session.exec(text("SET TRANSACTION READ ONLY"))  # type: ignore[call-overload]
        session.exec(  # type: ignore[call-overload]
            text(f"SET LOCAL statement_timeout = {int(args.statement_timeout_ms)}")
        )

    totals: dict[str, int] = {}
    with Session(create_ontology_cli_engine()) as session:
        begin()
        branch_ids = [branch.id for branch in merged_branches(session, args.branch_id)]
        session.rollback()
        for branch_id in branch_ids:
            begin()
            branch = session.get(ProjectBranch, branch_id)
            assert branch is not None
            plan = plan_branch(session, branch)
            counted = counted_only(session, branch)
            if args.apply and plan:
                apply_plan(session, branch, plan)
            if plan or counted:
                _print_branch(branch, plan, counted)
            for item in plan:
                outcome = (
                    "skipped" if item.skip_reason else ("promoted" if item.applied else "planned")
                )
                totals[outcome] = totals.get(outcome, 0) + 1
            if args.apply:
                session.commit()
            else:
                session.rollback()
    mode = "applied" if args.apply else "dry run"
    print(f"{mode}: {len(branch_ids)} merged branch(es) scanned, {totals or 'nothing to repair'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
