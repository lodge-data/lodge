"""Sealed requests and results for the existing durable-run worker lifecycle."""

import hashlib
import json
import uuid
from datetime import datetime
from typing import Any, cast

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict
from sqlalchemy import text, update
from sqlalchemy.engine import CursorResult
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session, col

from backend.core.auth.base import AuthUser
from backend.core.auth.db_assertions import sign_auth_assertion
from backend.core.auth.system_admin import is_system_admin_request
from backend.core.middleware.principal_context import get_access_principal
from backend.core.runtime import (
    RunCancellationRequested,
    RunLeaseLost,
    complete_run,
    lock_run_for_commit,
)
from backend.models.base import utcnow
from backend.models.modeling.qualification import ModelQualificationRead, ModelQualificationRun
from backend.modules.modeling.publication_access import require_publications
from backend.modules.modeling.publication_certification import EvidenceReference
from backend.modules.modeling.qualification_runtime import MODEL_QUALIFICATION_RUN_KIND as KIND


class ModelQualificationCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    deployment_id: uuid.UUID
    certification: EvidenceReference


class ModelQualificationRetry(BaseModel):
    model_config = ConfigDict(extra="forbid")
    idempotency_key: uuid.UUID


def _encoded(data: dict) -> str:
    return json.dumps(
        data, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    )


def _command(
    session: Session, command: str, data: dict, *, actor_id: uuid.UUID, worker: bool = False
) -> dict:
    if worker:
        from backend.workers.access_context import require_system_access

        require_system_access()
    else:
        principal = get_access_principal()
        if principal is None or principal.kind != "user" or principal.principal_id != str(actor_id):
            raise HTTPException(403, "The actual qualification publisher is required")
    encoded = _encoded(data)
    proof, signature = sign_auth_assertion(
        "lodge-db:model-qualification",
        {
            "actor": str(actor_id),
            "command": command,
            "worker": worker,
            "transaction": session.scalar(text("SELECT pg_current_xact_id()::text")),
            "backend": session.scalar(text("SELECT pg_backend_pid()")),
            "data_sha256": hashlib.sha256(encoded.encode()).hexdigest(),
        },
    )
    try:
        with session.connection().begin_nested():
            return session.scalar(
                text("SELECT public.lodge_model_qualification(:p,:s,:d)"),
                {"p": proof, "s": signature, "d": encoded},
            )
    except DBAPIError as exc:
        code = getattr(exc.orig, "pgcode", None)
        if code == "P7501":
            raise RunLeaseLost("The qualification lease is no longer current") from None
        if code == "P7502":
            raise RunCancellationRequested("Qualification cancelled by an operator") from None
        if code in {"42501", "55000"}:
            raise HTTPException(
                403 if code == "42501" else 409,
                "Qualification authority, source evidence, or pinned provider is unavailable",
            ) from None
        raise


def enqueue_qualification(
    session: Session, *, body: ModelQualificationCreate, actor: AuthUser
) -> tuple[ModelQualificationRead, bool]:
    require_publications(session)
    if not is_system_admin_request(actor):
        raise HTTPException(403, "System administrator qualification authority required")
    result = _command(
        session,
        "enqueue",
        {
            "id": str(uuid.uuid4()),
            "deployment_id": str(body.deployment_id),
            "certification_file_id": str(body.certification.file_id),
            "certification_sha256": body.certification.sha256,
        },
        actor_id=uuid.UUID(actor.user_id),
    )
    run_id = uuid.UUID(result["id"])
    return qualification_status(session, run_id, actor), bool(result["created"])


def qualification_status(
    session: Session, job_id: uuid.UUID, actor: AuthUser
) -> ModelQualificationRead:
    require_publications(session)
    if not is_system_admin_request(actor):
        raise HTTPException(403, "System administrator qualification authority required")
    data = _command(session, "status", {"id": str(job_id)}, actor_id=uuid.UUID(actor.user_id))
    detail = data.pop("error_detail_json", None)
    if detail is not None:
        data["error_detail"] = json.loads(detail)
    return ModelQualificationRead.model_validate(data)


def retry_qualification(
    session: Session, job_id: uuid.UUID, *, body: ModelQualificationRetry, actor: AuthUser
) -> tuple[ModelQualificationRead, bool]:
    require_publications(session)
    if not is_system_admin_request(actor):
        raise HTTPException(403, "System administrator qualification authority required")
    result = _command(
        session,
        "retry",
        {
            "id": str(uuid.uuid4()),
            "original_job_id": str(job_id),
            "idempotency_key": str(body.idempotency_key),
        },
        actor_id=uuid.UUID(actor.user_id),
    )
    identifier = uuid.UUID(result["id"])
    return qualification_status(session, identifier, actor), bool(result["created"])


def cancel_qualification(
    session: Session, job_id: uuid.UUID, actor: AuthUser
) -> ModelQualificationRead:
    require_publications(session)
    if not is_system_admin_request(actor):
        raise HTTPException(403, "System administrator qualification authority required")
    _command(session, "cancel", {"id": str(job_id)}, actor_id=uuid.UUID(actor.user_id))
    return qualification_status(session, job_id, actor)


def publication_data(session: Session, job_id: uuid.UUID, actor: AuthUser) -> dict:
    require_publications(session)
    if not is_system_admin_request(actor):
        raise HTTPException(403, "System administrator publication authority required")
    return _command(session, "require", {"id": str(job_id)}, actor_id=uuid.UUID(actor.user_id))


def restore_qualification_actor(session: Session, run: ModelQualificationRun) -> AuthUser:
    """The private enqueue receipt, not a public requested_by field, restores authority."""
    if run.requested_by is None:
        raise HTTPException(403, "The original qualification publisher is unavailable")
    data = _command(session, "restore", {"id": str(run.id)}, actor_id=run.requested_by, worker=True)
    return AuthUser.model_validate(data)


def capture_qualification_source(
    session: Session,
    *,
    job_id: uuid.UUID,
    lease_token: uuid.UUID,
    actor: AuthUser,
    file_id: uuid.UUID,
    sha256: str,
) -> None:
    _command(
        session,
        "source",
        {
            "id": str(job_id),
            "lease_token": str(lease_token),
            "file_id": str(file_id),
            "sha256": sha256,
        },
        actor_id=uuid.UUID(actor.user_id),
    )


def store_qualification_result(
    session: Session, *, run: ModelQualificationRun, lease_token: uuid.UUID, result: dict
) -> None:
    """Seal and terminalize in one fenced transaction; no publication is created."""
    if run.requested_by is None:
        raise HTTPException(403, "The original qualification publisher is unavailable")
    if (
        result.get("schema") != "lodge.platform-model-qualification.v1"
        or result.get("deployment_id") != str(run.deployment_id)
        or result.get("model_version_id") != str(run.model_version_id)
    ):
        raise ValueError("Qualification returned a different request identity")
    serialized = _encoded(result)
    payload = serialized.encode()
    digest = hashlib.sha256(payload).hexdigest()
    lock_run_for_commit(session, KIND, run.id, lease_token)
    sealed = _command(
        session,
        "complete",
        {
            "id": str(run.id),
            "lease_token": str(lease_token),
            "result_json": serialized,
            "result_sha256": digest,
            "result_size_bytes": len(payload),
            "publication_data": result["publication_data"],
            "source_files": result["source_files"],
        },
        actor_id=run.requested_by,
        worker=True,
    )
    complete_run(
        session,
        KIND,
        run.id,
        lease_token=lease_token,
        status="completed",
        values={
            "stage": "completed",
            "result_sha256": digest,
            "result_size_bytes": len(payload),
            "completed_at": datetime.fromisoformat(sealed["completed_at"]),
        },
    )


def record_qualification_error(
    session: Session,
    *,
    job_id: uuid.UUID,
    lease_token: uuid.UUID,
    message: str,
    failure_kind: str,
) -> None:
    """Retain full errors privately even when revoked authority caused the failure."""
    actor = session.scalar(
        text(
            "SELECT request->>'requested_by' FROM lodge_private.model_qualification_receipts "
            "WHERE job_id=:id"
        ),
        {"id": job_id},
    )
    if actor is None:
        raise RunLeaseLost("The qualification request receipt is unavailable")
    _command(
        session,
        "failure",
        {
            "id": str(job_id),
            "lease_token": str(lease_token),
            "message_json": json.dumps(message, ensure_ascii=True),
            "failure_kind": failure_kind,
        },
        actor_id=uuid.UUID(actor),
        worker=True,
    )


def finalize_qualification_cancellations(session: Session) -> int:
    """Finish an abandoned cancellation only after the former lease's reclaim grace."""
    now = utcnow()
    expires = col(ModelQualificationRun.lease_expires_at)
    result = session.execute(
        update(ModelQualificationRun)
        .where(col(ModelQualificationRun.status).in_(KIND.statuses.claimed))
        .where(col(ModelQualificationRun.cancel_requested_at).is_not(None))
        .where(expires.is_(None) | (expires < now - KIND.reclaim_grace))
        .values(
            status="cancelled",
            stage="cancelled",
            completed_at=now,
            lease_token=None,
            lease_expires_at=None,
            blocked_reason=None,
        ),
        execution_options={"synchronize_session": False},
    )
    return int(cast("CursorResult[Any]", result).rowcount or 0)
