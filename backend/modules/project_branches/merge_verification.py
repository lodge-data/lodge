"""Post-merge verification: Main after the flip shows what the branch showed.

The production counterpart of the sacred suite (``backend/tests/acceptance/branches``).
Every layered merge:

1. before the flip, after readiness and the pre-flip batches, reads a bounded,
   deterministic sample of the committed resources as the branch
   (``merge_verification_sample``, ``merge_verification_capture``);
2. after the flip has committed, reads the same sample as Main, compares the
   two with the suite's tolerance rules (``merge_views``), and runs the
   suite's dangling-reference invariant scoped to the merge's working copies
   and the sample (``main_references``);
3. records the result as ``report["verification"]`` on the merge run.

Both reads run in their own read session, outside the merge's transactions,
so they hold none of the flip's locks and never block it; each has a time
budget and a statement timeout. A verification that finds differences does not
undo the merge: the run succeeds, its stage reads
``completed_with_differences``, and the differences are logged at ERROR and
exported on ``/metrics`` for an operator. A verification that fails to run is
recorded as ``error`` and never fails the merge.
"""

from __future__ import annotations

import logging
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.base import utcnow
from backend.models.project_branches import ProjectBranch, ProjectBranchCommit
from backend.modules.project_branches.main_references import check_main_references
from backend.modules.project_branches.merge_verification_capture import (
    Capture,
    capture_view,
)
from backend.modules.project_branches.merge_verification_sample import (
    VerificationSample,
    select_sample,
)
from backend.modules.project_branches.merge_views import Normalizer, differences

logger = logging.getLogger(__name__)

SAMPLE_SIZE = 200
SEARCH_SAMPLE = 50
#: Wall-clock budgets per phase. The branch read runs before the flip, so its
#: budget is the most the verification can add before Main sees the merge.
BRANCH_BUDGET_SECONDS = 20.0
MAIN_BUDGET_SECONDS = 30.0
REFERENCE_BUDGET_SECONDS = 20.0
REFERENCE_STATEMENT_MS = 2_000

VERIFIED = "verified"
DIFFERENCES = "differences"
ERROR = "error"
PENDING = "pending"
INTERRUPTED = "interrupted"
STAGE_WITH_DIFFERENCES = "completed_with_differences"
RESUMED_AFTER_BATCHES = (
    "the run resumed after its pre-flip batches had rewritten the branch, "
    "so the branch view could not be read"
)


@dataclass
class BranchSnapshot:
    sample: VerificationSample | None = None
    capture: Capture | None = None
    seconds: dict[str, float] = field(default_factory=dict)
    error: str | None = None


@contextmanager
def _reader(session: Session, budget_seconds: float) -> Iterator[Session]:
    """A separate read session on the merge session's bind, always rolled back.

    On an engine bind (the worker) that is its own connection and transaction;
    on a connection bind (tests) a savepoint inside the caller's transaction.
    """

    reader = Session(bind=session.get_bind(), join_transaction_mode="create_savepoint")
    try:
        reader.execute(text(f"SET LOCAL statement_timeout = {int(budget_seconds * 1000)}"))
        yield reader
    finally:
        reader.rollback()
        reader.close()


def capture_branch_snapshot(
    session: Session, *, branch: ProjectBranch, commit: ProjectBranchCommit
) -> BranchSnapshot:
    """Read the sample as the branch; call it after the pre-flip batches."""

    snapshot = BranchSnapshot()
    started = time.monotonic()
    try:
        with _reader(session, BRANCH_BUDGET_SECONDS) as reader:
            with selected_branch_scope(branch.id):
                snapshot.sample = select_sample(
                    reader, branch=branch, commit=commit, size=SAMPLE_SIZE
                )
                snapshot.seconds["sample"] = round(time.monotonic() - started, 3)
                snapshot.capture = capture_view(
                    reader,
                    project_id=branch.project_id,
                    tenant_id=branch.tenant_id,
                    entities=snapshot.sample.entities,
                    datatables=snapshot.sample.datatables,
                    files=snapshot.sample.files,
                    branch=True,
                    deadline=started + BRANCH_BUDGET_SECONDS,
                    search_limit=SEARCH_SAMPLE,
                )
    except Exception as exc:  # noqa: BLE001 - verification never fails a merge
        logger.exception("merge verification: branch capture failed for branch %s", branch.id)
        snapshot.error = f"branch capture failed: {exc}"[:2000]
    snapshot.seconds["branch_capture"] = round(time.monotonic() - started, 3)
    return snapshot


def verify_merge(
    session: Session,
    *,
    branch: ProjectBranch,
    run_id: uuid.UUID,
    snapshot: BranchSnapshot,
    residual_rows: int = 0,
) -> dict[str, Any]:
    """Read the sample as Main after the flip and compare; the run's report entry.

    ``residual_rows`` is what the merge left on the residual branch (work that
    was not committed or did not merge). The branch view included it, so a
    difference may be explained by it; it is reported beside the differences.
    """

    seconds = dict(snapshot.seconds)
    result: dict[str, Any] = {
        "checked_at": utcnow().isoformat(),
        "seconds": seconds,
        "residual_rows": residual_rows,
    }
    if snapshot.error == RESUMED_AFTER_BATCHES:
        result.update(status=INTERRUPTED, error=snapshot.error)
        _alert(branch, run_id, result)
        return result
    try:
        if snapshot.error or snapshot.sample is None or snapshot.capture is None:
            raise RuntimeError(snapshot.error or "the branch was not captured")
        result.update(_verify(session, branch, snapshot, seconds))
    except Exception as exc:  # noqa: BLE001 - verification never fails a merge
        logger.exception("merge verification failed to run for merge run %s", run_id)
        result.update(status=ERROR, error=str(exc)[:2000])
    _alert(branch, run_id, result)
    return result


def _verify(
    session: Session, branch: ProjectBranch, snapshot: BranchSnapshot, seconds: dict[str, float]
) -> dict[str, Any]:
    sample, before = snapshot.sample, snapshot.capture
    assert sample is not None and before is not None
    captured = set(before.entities)
    started = time.monotonic()
    with _reader(session, MAIN_BUDGET_SECONDS + REFERENCE_BUDGET_SECONDS) as reader:
        with selected_branch_scope(None):
            after = capture_view(
                reader,
                project_id=branch.project_id,
                tenant_id=branch.tenant_id,
                entities=[entity for entity in sample.entities if entity.main_id in captured],
                datatables=sample.datatables,
                files=sample.files,
                branch=False,
                deadline=started + MAIN_BUDGET_SECONDS,
                search_limit=SEARCH_SAMPLE,
                library=any(key.startswith("library/") for key in before.view),
            )
            seconds["main_capture"] = round(time.monotonic() - started, 3)
            started = time.monotonic()
            references = check_main_references(
                reader,
                ids=sample.reference_ids,
                timeout_ms=REFERENCE_STATEMENT_MS,
                deadline=started + REFERENCE_BUDGET_SECONDS,
            )
            seconds["references"] = round(time.monotonic() - started, 3)
    compared = set(after.entities)
    # Only what both sides read: an entity or Library count the Main read did
    # not reach within its budget is left out, and the result says so.
    surfaces = sorted(key for key in before.view if _compared(key, compared, after.view))
    # The captures hold no owner labels, timings or row times, so of the
    # suite's rules only the working-copy -> Main id mapping has work to do.
    normalize = Normalizer({str(copy): str(main) for copy, main in sample.copies.items()})
    branch_view, main_view = normalize(before.view), normalize(after.view)
    found: list[str] = []
    by_surface: dict[str, dict[str, int]] = {}
    for key in surfaces:
        lines = differences(branch_view, main_view, [key])
        entry = by_surface.setdefault(_surface(key), {"compared": 0, "differences": 0})
        entry["compared"] += 1
        entry["differences"] += len(lines)
        found.extend(_readable(line, before.labels) for line in lines)
    status = DIFFERENCES if found or references.problems else VERIFIED
    return {
        "status": status,
        "complete": len(compared) == len(sample.entities)
        and not (before.skipped or after.skipped or references.skipped),
        "skipped_surfaces": sorted(set(before.skipped) | set(after.skipped)),
        "sample": {
            "entities": len(sample.entities),
            "compared": len(compared),
            "by_reason": sample.by_reason(),
            "candidates": sample.candidates,
            "datatables": len(sample.datatables),
            "files": len(sample.files),
            "skipped_sources": sample.skipped_sources,
        },
        "surfaces": by_surface,
        "difference_count": len(found),
        "differences": found,
        "references": {
            "ids": len(sample.reference_ids),
            "ids_limited": sample.reference_ids_limited,
            "columns_checked": references.checked,
            "problems": references.problems,
            "skipped": references.skipped,
        },
    }


def _compared(key: str, entities: set[uuid.UUID], main_view: dict[str, Any]) -> bool:
    """Whether both sides read ``key``: its entity was reached on Main, and a
    budgeted read (name search, Library counts) ran on Main too. Every other
    surface of a reached entity is always written, so its absence is a finding."""

    if key.startswith("entity:"):
        reached = uuid.UUID(key[7:43]) in entities
        return reached and (not key.endswith("/search") or key in main_view)
    return key in main_view


def _surface(key: str) -> str:
    """``entity:<id>/relationships`` -> ``relationships``; ``datatable:<id>`` -> ``datatables``."""

    if key.startswith("entity:"):
        return key.split("/", 1)[1]
    if key.startswith(("datatable:", "file:")):
        return key.split(":", 1)[0] + "s"
    return key.replace("/", "_")


def _readable(line: str, labels: dict[uuid.UUID, str]) -> str:
    """Name the entity a difference line is about: ``entity 'Ada Lane' (<id>)/...``.

    Property values and whole records are not repeated, only scalars such as
    totals, names and flags: the run is readable with ``branch.read``, which
    does not clear a reader for policy-governed values. The path says what
    differs; the record itself shows the values to whoever may read them.
    """

    path, separator, detail = line.partition(": ")
    if separator and detail.startswith("branch=") and ("/properties" in path or "{" in detail):
        line = f"{path}: values differ"
    if not line.startswith("entity:"):
        return line
    entity_id = line[7:43]
    try:
        name = labels.get(uuid.UUID(entity_id))
    except ValueError:
        return line
    return f"entity {name!r} ({entity_id}){line[43:]}" if name else line


def _alert(branch: ProjectBranch, run_id: uuid.UUID, result: dict[str, Any]) -> None:
    status = result.get("status")
    seconds = result.get("seconds", {})
    if status == VERIFIED:
        logger.info(
            "merge verification passed: run=%s branch=%s project=%s seconds=%s",
            run_id,
            branch.id,
            branch.project_id,
            seconds,
        )
        return
    references = result.get("references") or {}
    logger.error(
        "merge verification %s: run=%s branch=%s project=%s differences=%s "
        "reference_problems=%s seconds=%s first=%s error=%s",
        status,
        run_id,
        branch.id,
        branch.project_id,
        result.get("difference_count", 0),
        len(references.get("problems") or []),
        seconds,
        (result.get("differences") or [])[:5],
        result.get("error"),
    )


def interrupted(report: dict[str, Any]) -> dict[str, Any]:
    """A retried merge whose earlier attempt stopped after the flip, mid-verification.

    The branch view is gone with that attempt, so the merge is reported
    unverified rather than verified.
    """

    verification = report.get("verification")
    if not isinstance(verification, dict) or verification.get("status") != PENDING:
        return report
    return {
        **report,
        "verification": {
            **verification,
            "status": INTERRUPTED,
            "error": "the worker stopped after the flip, before verification finished",
        },
    }


__all__ = [
    "BranchSnapshot",
    "DIFFERENCES",
    "ERROR",
    "INTERRUPTED",
    "PENDING",
    "STAGE_WITH_DIFFERENCES",
    "VERIFIED",
    "capture_branch_snapshot",
    "interrupted",
    "verify_merge",
]
