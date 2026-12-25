"""Draft, approve, reject and revert access change sets.

An agent drafts. A person decides. Drafting checks the operations by running
them as an approval would, inside a savepoint that is rolled back, then stores
them and asks the governance worker for a plain-English preview. Approval and
revert apply the operations as the deciding person, in the caller's
transaction, so the same person-only write gate guards every access change.

Every function here writes its audit events into the caller's transaction and
appends their ids to ``audits``. The caller commits once, then hands the ids to
``deliver_audits``, so a change and its audit trail land together or not at all.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, col, select

from backend.core.auth.base import AuthUser
from backend.core.ops.audit_log import record_event
from backend.core.ops.audit_streaming import enqueue_delivery
from backend.models.access.change_sets import AccessChangeSet
from backend.models.agent_input_requests import AgentInputRequest
from backend.models.projects.projects import Project
from backend.modules.agent_input_requests import service as cards
from backend.modules.agent_input_requests.schemas import MAX_BODY_CHARS, InputRequestCreate
from backend.modules.permissions.access_changes import operations as ops
from backend.modules.permissions.access_changes.apply import (
    Applied,
    Approver,
    ChangeSetError,
    apply_operations,
)
from backend.modules.permissions.data_access import work

PREVIEW_PENDING = {"queued", "running", "cancelling"}


def request_digest(draft: ops.ChangeSetDraft) -> str:
    """Fingerprint of what was asked, so a retried request is recognized."""
    body = {
        "title": draft.title,
        "summary": draft.summary,
        "operations": ops.dump(draft.operations),
    }
    return hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()


def validate(
    session: Session, project: Project, operations: list[ops.Operation], drafter: uuid.UUID
) -> None:
    """Run the operations exactly as approval would, then undo them."""
    savepoint = session.begin_nested()
    try:
        apply_operations(session, project, operations, Approver.for_validation(None, drafter))
    finally:
        savepoint.rollback()


def _existing(session: Session, project_id: uuid.UUID, key: str) -> AccessChangeSet | None:
    return session.scalars(
        select(AccessChangeSet).where(
            col(AccessChangeSet.project_id) == project_id,
            col(AccessChangeSet.idempotency_key) == key,
        )
    ).first()


def _replay(row: AccessChangeSet, digest: str) -> AccessChangeSet:
    if row.request_digest != digest:
        raise ChangeSetError(
            None,
            "This idempotency key was already used for a different change. "
            "Use a new key for a new change.",
            status=409,
        )
    return row


def draft_change_set(
    session: Session,
    project: Project,
    draft: ops.ChangeSetDraft,
    *,
    drafter: uuid.UUID,
    api_key_id: uuid.UUID | None,
    via: str,
    actor: AuthUser,
    audits: list[str],
) -> tuple[AccessChangeSet, bool]:
    """Store a checked draft and ask a person to decide. Returns (row, created)."""
    digest = request_digest(draft)
    if draft.idempotency_key:
        found = _existing(session, project.id, draft.idempotency_key)
        if found is not None:
            return _replay(found, digest), False
    operations = ops.with_identifiers(list(draft.operations))
    validate(session, project, operations, drafter)
    row = AccessChangeSet(
        tenant_id=project.tenant_id,
        project_id=project.id,
        title=draft.title,
        summary=draft.summary,
        operations=ops.dump(operations),
        idempotency_key=draft.idempotency_key,
        request_digest=digest,
        requested_by_user_id=drafter,
        requested_by_api_key_id=api_key_id,
        requested_via=via,
    )
    savepoint = session.begin_nested()
    try:
        session.add(row)
        session.flush()
        savepoint.commit()
    except IntegrityError:
        savepoint.rollback()
        assert draft.idempotency_key is not None
        raced = _existing(session, project.id, draft.idempotency_key)
        if raced is None:
            raise
        return _replay(raced, digest), False
    row.preview_job_id = work.enqueue_job(
        session, project.id, "rule_preview", {"change_set_id": str(row.id)}, drafter
    )
    card = cards.create_input_request(
        session,
        project=project,
        draft=InputRequestCreate(
            kind="confirm",
            title=f"Approve access change: {draft.title}"[:200],
            body=_card_body(draft),
            payload={cards.ACCESS_CHANGE_PAYLOAD_KEY: str(row.id)},
        ),
        requested_by_user_id=drafter,
        requested_by_api_key_id=api_key_id,
        requested_via=via,
        conversation_id=None,
        actor=actor,
        access_change_audit=audits,
    )
    row.input_request_id = card.id
    session.add(row)
    _record(session, actor, row, "access.change_set.drafted", audits, via=via)
    session.flush()
    return row, True


def _card_body(draft: ops.ChangeSetDraft) -> str:
    lines = [draft.summary.strip()] if draft.summary.strip() else []
    lines.append(
        "Open this change to see, person by person, what they will gain or lose "
        "before you approve it."
    )
    return "\n\n".join(lines)[:MAX_BODY_CHARS]


def get_change_set(
    session: Session, project_id: uuid.UUID, change_set_id: uuid.UUID
) -> AccessChangeSet | None:
    row = session.get(AccessChangeSet, change_set_id)
    if row is None or row.project_id != project_id:
        return None
    return row


def list_change_sets(
    session: Session, project_id: uuid.UUID, *, status: str | None, limit: int, offset: int
) -> list[AccessChangeSet]:
    query = select(AccessChangeSet).where(col(AccessChangeSet.project_id) == project_id)
    if status is not None:
        query = query.where(col(AccessChangeSet.status) == status)
    query = query.order_by(col(AccessChangeSet.created_at).desc()).limit(limit).offset(offset)
    return list(session.scalars(query))


def _lock(session: Session, row: AccessChangeSet, wanted: str, action: str) -> None:
    session.refresh(row, with_for_update=True)
    if row.status != wanted:
        raise ChangeSetError(
            None, f"This change was already {row.status}, so it cannot be {action}.", 409
        )


def _close_card(
    session: Session,
    project: Project,
    row: AccessChangeSet,
    approved: bool,
    user: AuthUser,
    audits: list[str],
) -> None:
    if row.input_request_id is None:
        return
    card = session.get(AgentInputRequest, row.input_request_id)
    if card is None or card.status != "pending":
        return
    cards.answer_input_request(
        session,
        project=project,
        row=card,
        answer=approved,
        user_id=uuid.UUID(str(user.user_id)),
        actor=user,
        access_change_audit=audits,
    )


def _require_preview(session: Session, row: AccessChangeSet) -> None:
    job = work.get_job(session, row.project_id, row.preview_job_id) if row.preview_job_id else None
    if job is None or job["status"] in PREVIEW_PENDING:
        raise ChangeSetError(
            None, "The preview of this change is not ready yet. Review it, then approve.", 409
        )
    result = job.get("result") or {}
    if job["status"] != "succeeded" or result.get("error"):
        raise ChangeSetError(
            None,
            "This change could not be previewed, so it cannot be approved. "
            "Reject it and ask for a corrected change.",
            409,
        )


def approve(
    session: Session,
    project: Project,
    row: AccessChangeSet,
    approver: Approver,
    note: str | None,
    audits: list[str],
) -> Applied:
    """Apply the whole change as the approving person. The caller commits."""
    assert approver.user is not None and not approver.validating
    _lock(session, row, "pending", "approved")
    _require_preview(session, row)
    applied = apply_operations(
        session, project, ops.load(row.operations), approver, change_set_id=row.id
    )
    now = datetime.now(timezone.utc)
    row.status = "applied"
    row.inverse_operations = ops.dump(applied.inverse)
    row.applied_result = applied.result()
    row.pending_cleanup = ops.dump(applied.deferred) or None
    row.decided_by_user_id = approver.actor.user_id
    row.decided_at = now
    row.decision_note = note
    session.add(row)
    audits.extend(applied.audit_ids)
    _close_card(session, project, row, True, approver.user, audits)
    _record(session, approver.user, row, "access.change_set.applied", audits)
    session.flush()
    return applied


def reject(
    session: Session,
    project: Project,
    row: AccessChangeSet,
    user: AuthUser,
    note: str | None,
    audits: list[str],
) -> None:
    """Close the change without applying anything. The caller commits."""
    _lock(session, row, "pending", "rejected")
    row.status = "rejected"
    row.decided_by_user_id = uuid.UUID(str(user.user_id))
    row.decided_at = datetime.now(timezone.utc)
    row.decision_note = note
    session.add(row)
    _close_card(session, project, row, False, user, audits)
    _record(session, user, row, "access.change_set.rejected", audits)
    session.flush()


def revert(
    session: Session,
    project: Project,
    row: AccessChangeSet,
    approver: Approver,
    audits: list[str],
) -> Applied:
    """Undo an applied change as one unit, as the reverting person. The caller commits."""
    assert approver.user is not None and not approver.validating
    _lock(session, row, "applied", "reverted")
    if row.pending_cleanup:
        raise ChangeSetError(
            None,
            "This change is still removing keys it no longer uses. Try again in a minute.",
            409,
        )
    applied = apply_operations(
        session, project, ops.load(row.inverse_operations or []), approver, change_set_id=row.id
    )
    row.status = "reverted"
    row.pending_cleanup = ops.dump(applied.deferred) or None
    row.reverted_by_user_id = approver.actor.user_id
    row.reverted_at = datetime.now(timezone.utc)
    session.add(row)
    audits.extend(applied.audit_ids)
    _record(session, approver.user, row, "access.change_set.reverted", audits)
    session.flush()
    return applied


def _record(
    session: Session,
    user: AuthUser,
    row: AccessChangeSet,
    event: str,
    audits: list[str],
    **details: Any,
) -> None:
    event_id = record_event(
        session=session,
        event_type=event,
        actor=user,
        target_type="access_change_set",
        target_id=str(row.id),
        details={"project_id": str(row.project_id), "title": row.title, **details},
        required=True,
        defer_commit=True,
    )
    assert event_id is not None
    audits.append(event_id)


def deliver_audits(session: Session, audits: list[str]) -> None:
    """Queue external delivery of audit events, after the transaction committed."""
    for event_id in audits:
        enqueue_delivery(event_id, session)
