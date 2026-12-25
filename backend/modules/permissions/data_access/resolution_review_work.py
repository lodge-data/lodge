"""Preview exact resolution inputs, then atomically apply a reviewed revision."""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from time import monotonic
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.knowledge.identity_resolution import EntityGraphRevision
from backend.modules.permissions.data_access import resolution_review_sources as source
from backend.modules.permissions.data_access import work
from backend.modules.permissions.data_access.resolution_authority import (
    lock_resolution_authority,
    require_resolution_authority,
    resolution_rule_versions,
)
from backend.modules.permissions.data_access.rule_store import RuleConflict


class ReviewCancelled(RuntimeError):
    """The operator cancelled the work or its exact lease is no longer current."""


def _current(session: Session, item: work.WorkItem, *, lock: bool = False) -> dict[str, Any]:
    row = (
        session.execute(
            text(
                "SELECT * FROM lodge_private.resolution_input_reviews WHERE id=:id AND "
                "project_id=:p" + (" FOR UPDATE" if lock else "")
            ),
            {"id": uuid.UUID(item.payload["resolution_review_id"]), "p": item.project_id},
        )
        .mappings()
        .one_or_none()
    )
    if row is None or row["revoked_at"] is not None:
        raise RuleConflict("This resolution input review was withdrawn")
    actor = row["approved_by"] if item.payload["action"] == "apply" else row["requested_by"]
    expected_work = (
        row["apply_work_id"] if item.payload["action"] == "apply" else row["preview_work_id"]
    )
    if actor != item.requested_by or expected_work != item.id:
        raise RuleConflict("The resolution review does not belong to this work item")
    assert item.project_id is not None
    require_resolution_authority(session, item.project_id, actor)
    versions = resolution_rule_versions(session, item.project_id)
    if row["rule_versions"] and row["rule_versions"] != versions:
        raise RuleConflict("Protected input rules changed. Review the current source.")
    return dict(row)


class ReviewProgress:
    """Persist controls independently while the activation transaction stays atomic."""

    def __init__(self, item: work.WorkItem, open_session: Callable[[], Session]):
        self.item, self.open_session = item, open_session
        self.completed = 0
        self.label = "Checking resolution inputs"

    def checkpoint(self) -> None:
        with self.open_session() as control:
            _current(control, self.item)
            if not work.heartbeat(control, self.item, processed=self.completed, cursor=self.label):
                raise ReviewCancelled("The resolution review was cancelled or its lease expired")
            control.commit()

    def operation_start(
        self, operation: str, *, label: str, unit: str, total: int | None = None
    ) -> None:
        self.label = label
        self.completed = 0
        self.checkpoint()

    def operation_progress_set(self, completed: int) -> None:
        self.completed = completed
        self.checkpoint()

    def operation_clear(self) -> None:
        self.checkpoint()


def run_resolution_review(
    session: Session, item: work.WorkItem, open_session: Callable[[], Session]
) -> dict[str, Any]:
    review = _current(session, item)
    if review["source_kind"] == "claims":
        from backend.modules.permissions.data_access.resolution_claim_review import run_claim_review

        return run_claim_review(session, item, review, open_session)
    revision = session.get(EntityGraphRevision, review["revision_id"])
    if (
        revision is None
        or revision.project_id != item.project_id
        or revision.tenant_id != item.tenant_id
    ):
        raise RuleConflict("The reviewed resolution is no longer available")
    monitor = ReviewProgress(item, open_session)
    with tenant_scope(item.tenant_id), selected_branch_scope(revision.project_branch_id):
        snapshot = session.scalar(
            text("SELECT lodge_private.resolution_revision_snapshot(:r)"), {"r": revision.id}
        )
        if snapshot != review["revision_snapshot"]:
            raise RuleConflict("The resolution changed. Review the current source.")
        if item.payload["action"] == "preview":
            return _preview(session, item, revision, monitor)
        if item.payload["action"] != "apply":
            raise RuleConflict("Unknown resolution review action")
        return _apply(session, item, revision, review, monitor)


def _preview(
    session: Session, item: work.WorkItem, revision: EntityGraphRevision, monitor: ReviewProgress
):
    assert item.project_id is not None
    review = uuid.UUID(item.payload["resolution_review_id"])
    versions = resolution_rule_versions(session, item.project_id)
    session.execute(
        text(
            "UPDATE lodge_private.resolution_input_reviews SET rule_versions=CAST(:versions "
            "AS jsonb),preview_completed_at=NULL,evidence_digest=NULL WHERE id=:id"
        ),
        {"id": review, "versions": json.dumps(versions)},
    )
    source.capture_pairs(session, review, revision)
    if not work.publication_fence(session, item):
        raise ReviewCancelled("The source preview no longer owns its lease")
    session.commit()

    def step(processed: int):
        if not work.publication_fence(session, item):
            raise ReviewCancelled("The source preview no longer owns its lease")
        session.commit()
        monitor.operation_progress_set(processed)

    count = source.sources(session, review, capture=True, step=step)
    current = _current(session, item, lock=True)
    source.assert_pairs(session, current, revision)
    digest = source.evidence_digest(session, review)
    if not work.publication_fence(session, item):
        raise ReviewCancelled("The source preview no longer owns its lease")
    session.execute(
        text(
            "UPDATE lodge_private.resolution_input_reviews SET "
            "preview_completed_at=now(),input_count=:count,evidence_digest=:digest WHERE "
            "id=:id"
        ),
        {"id": review, "count": count, "digest": digest},
    )
    return {"previewed": True, "inputs": count, "review_id": str(review)}


def _apply(
    session: Session,
    item: work.WorkItem,
    revision: EntityGraphRevision,
    review: dict[str, Any],
    monitor: ReviewProgress,
):
    from backend.modules.ontology.identity_resolution.revisions.revision_helpers import (
        lock_entity_graph_revision_project,
    )
    from backend.modules.ontology.identity_resolution.revisions.revisions import (
        activate_entity_graph_revision,
    )

    if review["approved_at"] is None or review["evidence_digest"] != source.evidence_digest(
        session, review["id"]
    ):
        raise RuleConflict("Completed, unchanged source evidence must be approved first")
    if review["applied_at"] is not None:
        return {"applied": True, "review_id": str(review["id"])}
    published = monotonic()
    lock_resolution_authority(session, revision.project_id, review["approved_by"])
    lock_entity_graph_revision_project(
        session, tenant_id=item.tenant_id, project_id=revision.project_id
    )
    source.assert_pairs(session, review, revision)
    source.sources(session, review["id"], capture=False, step=monitor.operation_progress_set)
    monitor.checkpoint()
    activate_entity_graph_revision(
        session,
        revision_id=revision.id,
        tenant_id=item.tenant_id,
        actor_id=review["approved_by"],
        run_progress=monitor,
        apply_read_model_in_transaction=True,
        input_review_id=review["id"],
    )
    # Authority withdrawal serializes through the existing governance lock.
    # Cancellation and exact-review withdrawal remain independently writable.
    lock_resolution_authority(session, revision.project_id, review["approved_by"])
    _current(session, item, lock=True)
    if not work.publication_fence(session, item):
        raise ReviewCancelled("The reviewed application no longer owns its lease")
    session.execute(
        text("UPDATE lodge_private.resolution_input_reviews SET applied_at=now() WHERE id=:id"),
        {"id": review["id"]},
    )
    return {
        "applied": True,
        "review_id": str(review["id"]),
        "revision_id": str(revision.id),
        "publication_seconds": round(monotonic() - published, 6),
    }
