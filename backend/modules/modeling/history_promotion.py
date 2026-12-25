"""Carry verified original receipts through the exact leased model merge."""

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import text
from sqlmodel import Session

from backend.core.auth.db_assertions import sign_auth_assertion
from backend.core.middleware.principal_context import in_http_request
from backend.workers.access_context import system_access_active


def _command(session: Session, phase: str, *, branch_id, source_model_id, target_model_id) -> int:
    job = session.info.get("model_history_merge_lease")
    if not session.info.get("allow_project_branch_promotion") or not job or in_http_request():
        raise PermissionError("Model history promotion requires a leased branch worker")
    if not system_access_active():
        raise PermissionError("Model history promotion requires a reviewed worker")
    payload, signature = sign_auth_assertion(
        "lodge-db:model-history-promotion",
        {
            "phase": phase,
            "run": str(job[0]),
            "lease": str(job[1]),
            "branch": str(branch_id),
            "source_model": str(source_model_id),
            "target_model": str(target_model_id),
            "transaction": session.scalar(text("SELECT pg_current_xact_id()::text")),
            "backend": session.scalar(text("SELECT pg_backend_pid()")),
        },
    )
    return int(
        session.execute(
            text("SELECT lodge_promote_model_snapshot(:proof,:signature)"),
            {"proof": payload, "signature": signature},
        ).scalar_one()
    )


@contextmanager
def promote_model_history(
    session: Session, *, branch_id, source_model_id, target_model_id
) -> Iterator[None]:
    arguments = dict(
        branch_id=branch_id, source_model_id=source_model_id, target_model_id=target_model_id
    )
    session.flush()
    expected = _command(session, "begin", **arguments)
    yield
    session.flush()
    if _command(session, "finish", **arguments) != expected:
        raise PermissionError("The model history promotion did not preserve every original receipt")
