"""Readiness checks that read the whole branch, and the check result shape.

The per-entry checks run a page of commit entries at a time
(``branch_checks_regular``); these read the branch once per verdict: tombstone
dependencies, unsettled archived overlays, uncommitted changes, and runs still
writing the graph.
Stored readiness (``readiness_store``) recomputes them on every check.
"""

from __future__ import annotations

from typing import Any

from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import exact_branch_scope_clause
from backend.models.assets.graph_executions import AssetGraphExecution
from backend.models.assets.sync_previews import ConnectorSyncPreview
from backend.models.connectors.ingestion_jobs import IngestionJob
from backend.models.knowledge.identity_resolution import (
    ACTIVE_RESOLUTION_RUN_STATUSES,
    EntityResolutionRun,
)
from backend.models.knowledge.ontology_extraction_batches import OntologyExtractionBatch
from backend.models.modeling.serving import ModelDeployment
from backend.models.pipelines.runs import ManagedPipelineRun
from backend.models.project_branches import ProjectBranch
from backend.models.tables.tabular_ontology import (
    MATERIALIZATION_RUN_STATUSES,
    TabularOntologyMaterializationRun,
)
from backend.models.tables.tabular_ontology_purge import (
    MAPPING_PURGE_STATUSES,
    TabularOntologyMappingPurgeRun,
)
from backend.modules.modeling.deployments import ACTIVE_DEPLOYMENT_STATUSES
from backend.modules.project_branches.branch_conflicts import AUTO_SKIPPABLE, BranchConflict
from backend.modules.project_branches.discard import summarize_unsettled_archived_entity_overlays
from backend.modules.project_branches.stage_state import uncommitted_changes, uncommitted_detail

_ACTIVE_BRANCH_RUNTIME = (
    ("workflow", ManagedPipelineRun, frozenset({"pending", "running", "awaiting_approval"})),
    ("ingestion", IngestionJob, frozenset({"pending", "running"})),
    ("connector preview", ConnectorSyncPreview, frozenset({"pending", "running"})),
    ("extraction", OntologyExtractionBatch, frozenset({"queued", "running"})),
    ("resolution", EntityResolutionRun, frozenset(ACTIVE_RESOLUTION_RUN_STATUSES)),
    # Both of these read from the run kind's vocabulary rather than a
    # hand-written pair. A run the recovery sweep has flagged ``stalled`` is
    # still claimed and its worker is still writing the graph; a hand-written
    # ('queued','running') would let a branch merge straight past it, which is
    # the concurrent-writer case this gate exists to stop.
    (
        "materialization",
        TabularOntologyMaterializationRun,
        frozenset(MATERIALIZATION_RUN_STATUSES.active),
    ),
    ("mapping purge", TabularOntologyMappingPurgeRun, frozenset(MAPPING_PURGE_STATUSES.active)),
    ("asset graph", AssetGraphExecution, frozenset({"queued", "running"})),
    # A live branch deployment keeps its cloud app serving, and billing, after
    # the purge deletes its row; it must be stopped before the merge.
    (
        "model deployment",
        ModelDeployment,
        frozenset(ACTIVE_DEPLOYMENT_STATUSES),
    ),
)


def branch_global_checks(
    session: Session,
    branch: ProjectBranch,
    commit: Any,
    *,
    deleted_entity_ids: list[Any] | None = None,
) -> dict[str, dict[str, Any]]:
    """The checks that read the whole branch rather than a page of entries.

    ``deleted_entity_ids`` limits the deletion dependencies to those entity
    tombstones (stored readiness re-checks only the ones that could change).
    """

    from backend.modules.project_branches.branch_check_batches import deletion_dependencies
    from backend.modules.project_branches.branch_checks_mapping_references import (
        mapping_reference_dependencies,
    )

    return {
        "all_changes_committed": uncommitted_check(
            uncommitted_changes(session, branch.id, example_limit=0)[0]
        ),
        "entity_delete_dependencies": deletion_check(
            *deletion_dependencies(session, branch, commit, entity_ids=deleted_entity_ids)
        ),
        "mapping_reference_dependencies": mapping_reference_check(
            *mapping_reference_dependencies(session, branch, commit)
        ),
        "archived_entity_overlays": archived_check(
            *summarize_unsettled_archived_entity_overlays(session, branch=branch)
        ),
        "runs_settled": runs_check(open_branch_runs(session)),
    }


def uncommitted_check(count: int) -> dict[str, Any]:
    """A merge carries commits only: like git, it refuses a branch with uncommitted work.

    The count, not examples: the change list pages through every one of them
    (states untracked, modified, deleted and staged).
    """

    return check(
        "all_changes_committed",
        count == 0,
        "Every change on the branch is committed" if not count else uncommitted_detail(count),
        count=count,
    )


def deletion_check(count: int, examples: list[str]) -> dict[str, Any]:
    return check(
        "entity_delete_dependencies",
        count == 0,
        "Every deleted entity's Main relationships are committed"
        if not count
        else f"{count} uncommitted Main relationship reference(s)",
        examples=examples[:5],
        count=count,
    )


def mapping_reference_check(count: int, examples: list[str]) -> dict[str, Any]:
    return check(
        "mapping_reference_dependencies",
        count == 0,
        "No remaining mapping references a table or mapping this branch removes"
        if not count
        else (
            f"{count} mapping reference(s) to a table or mapping this branch removes; "
            "keep the target or commit the edit that stops using it"
        ),
        examples=examples[:5],
        count=count,
    )


def archived_check(count: int, examples: list[str]) -> dict[str, Any]:
    return check(
        "archived_entity_overlays",
        count == 0,
        (
            "No unsettled archived entity working copies hide Main"
            if not count
            else (
                f"{count} unsettled archived entity working "
                "copy/copies hide inherited Main records; discard or commit them"
            )
        ),
        examples=examples,
        count=count,
    )


def runs_check(open_runs: list[tuple[str, Any]]) -> dict[str, Any]:
    return check(
        "runs_settled",
        not open_runs,
        "All branch runs are settled"
        if not open_runs
        else f"{len(open_runs)} branch runtime(s) still active",
        examples=[f"{label}: {row_id}" for label, row_id in open_runs[:5]],
        count=len(open_runs),
    )


def open_branch_runs(session: Session) -> list[tuple[str, Any]]:
    """The checked-out branch's own active runtimes (never Main's, which a
    branch read of a non-exact table such as ``model_deployments`` overlays)."""

    return [
        (label, row_id)
        for label, model, statuses in _ACTIVE_BRANCH_RUNTIME
        for row_id in session.exec(
            select(col(model.id))
            .where(col(model.status).in_(statuses))
            .where(exact_branch_scope_clause(model))
        ).all()
    ]


def conflict_check(
    name: str,
    conflicts: list[BranchConflict],
    *,
    passed_detail: str,
    failed_detail: str,
) -> dict[str, Any]:
    """A check whose failures are addressable rows, not just a count.

    ``count`` is the whole set. The examples remain for an operator skimming
    the UI, but they are no longer the only way to learn what failed: the
    rows themselves are reachable through the conflict index, keyed by the
    change_id that resolves each one.

    A set that is entirely auto-skippable does not fail. A committed resource
    byte-identical to one already in Main is not an obstacle, it is work
    already done: git drops an already-applied hunk rather than refusing the
    merge, and the merge here drops it too (see ``merge.py``). Failing on it
    stranded whole commits behind duplicates that nobody needed to decide
    about, which is how a branch with two good tables ended up reverted
    wholesale to escape 42 redundant relationships.
    """

    blocking = [conflict for conflict in conflicts if conflict.reason not in AUTO_SKIPPABLE]
    if conflicts and not blocking:
        return check(
            name,
            True,
            f"{len(conflicts)} already in Main; the merge will skip them",
            examples=[conflict.display_name for conflict in conflicts[:5]],
            count=len(conflicts),
            auto_skippable=len(conflicts),
        )

    return check(
        name,
        not conflicts,
        passed_detail if not conflicts else f"{len(conflicts)} {failed_detail}",
        examples=[conflict.display_name for conflict in conflicts[:5]],
        count=len(conflicts),
        auto_skippable=sum(1 for c in conflicts if c.reason in AUTO_SKIPPABLE) or None,
    )


def check(
    name: str,
    passed: bool,
    detail: str,
    *,
    examples: list[str] | None = None,
    count: int | None = None,
    auto_skippable: int | None = None,
) -> dict[str, Any]:
    return {
        "name": name,
        "status": "passed" if passed else "failed",
        "detail": detail,
        **({"examples": examples} if examples else {}),
        # The full size of the failing set. ``examples`` is capped at five for
        # readability; without this a caller could not tell five from five
        # hundred, and an agent would treat the examples as the whole list.
        **({"count": count} if count else {}),
        **({"auto_skippable": auto_skippable} if auto_skippable else {}),
    }


__all__ = [
    "archived_check",
    "uncommitted_check",
    "branch_global_checks",
    "mapping_reference_check",
    "check",
    "conflict_check",
    "deletion_check",
    "open_branch_runs",
    "runs_check",
]
