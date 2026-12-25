"""Persist row-derived model input evidence for one immutable source and current head.

Verifying a retained model input re-reads its original snapshot and the current
table. Both are immutable for a given pair of transactions and rule manifests,
so the requirements derived from their rows are computed once and reused. The
reader-specific checks (scope, live table floors, columns, markings) still run
on every read; only the row scan is skipped.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.core.auth.db_assertions import sign_auth_assertion
from backend.core.middleware.principal_context import get_access_principal
from backend.core.middleware.tenant_context import get_tenant_id

#: Bump when the derivation of the stored requirement sets changes, in the same
#: change as a migration that clears ``model_input_evidence`` and its attempts:
#: staleness is decided per input head, so an unreachable older row would
#: otherwise keep its runs from being warmed again.
ALGORITHM = 2
_AUDIENCE = "lodge-db:model-input-evidence"


@dataclass(frozen=True)
class InputEvidenceKey:
    project_id: uuid.UUID
    source_table_id: uuid.UUID
    source_transaction_id: uuid.UUID
    current_table_id: uuid.UUID
    current_transaction_id: uuid.UUID
    digest: str

    @classmethod
    def build(
        cls,
        *,
        table,
        transaction_id: uuid.UUID,
        current,
        names: Sequence[str],
        source_head: dict[str, Any],
        current_head: dict[str, Any] | None,
        migration_review: bool,
    ) -> InputEvidenceKey:
        """``current_head`` is None when the rows are not matched to the current table."""
        identity = {
            "algorithm": ALGORITHM,
            "source_table": str(table.id),
            "source_transaction": str(transaction_id),
            "current_table": str(current.id),
            "current_transaction": str(current.live_transaction_id),
            "names": list(names),
            "source_manifest": source_head["manifest"],
            "current_manifest": current_head["manifest"] if current_head is not None else None,
            "migration_review": migration_review,
        }
        encoded = json.dumps(identity, sort_keys=True, separators=(",", ":"), default=str)
        return cls(
            project_id=current.project_id,
            source_table_id=table.id,
            source_transaction_id=transaction_id,
            current_table_id=current.id,
            current_transaction_id=current.live_transaction_id,
            digest=hashlib.sha256(encoded.encode()).hexdigest(),
        )


@dataclass(frozen=True)
class InputEvidence:
    """Requirements of the original rows and of their matched current rows.

    ``matched`` is False when some original row has no current copy; that
    outcome is as immutable as the requirement sets and is reused the same way.
    """

    matched: bool
    original_reads: frozenset[str]
    original_exports: frozenset[str]
    matched_reads: frozenset[str]
    matched_exports: frozenset[str]

    @classmethod
    def open_rows(cls) -> InputEvidence:
        """No row carries a restriction, so there is nothing to match or require."""
        none: frozenset[str] = frozenset()
        return cls(True, none, none, none, none)

    def encode(self) -> str:
        return json.dumps(
            {
                "matched": self.matched,
                "original_reads": sorted(self.original_reads),
                "original_exports": sorted(self.original_exports),
                "matched_reads": sorted(self.matched_reads),
                "matched_exports": sorted(self.matched_exports),
            },
            separators=(",", ":"),
        )

    @classmethod
    def decode(cls, value: dict[str, Any]) -> InputEvidence:
        return cls(
            matched=bool(value["matched"]),
            original_reads=frozenset(map(str, value["original_reads"])),
            original_exports=frozenset(map(str, value["original_exports"])),
            matched_reads=frozenset(map(str, value["matched_reads"])),
            matched_exports=frozenset(map(str, value["matched_exports"])),
        )


def load_input_evidence(session: Session, key: InputEvidenceKey) -> InputEvidence | None:
    stored = _command(session, "get", key=key)
    return InputEvidence.decode(stored) if stored is not None else None


def store_input_evidence(key: InputEvidenceKey, evidence: InputEvidence) -> None:
    """Commit in a short control transaction: model reads run in savepoints that roll back."""
    from backend.core.db.session import get_control_session

    with get_control_session() as session:
        _command(session, "put", key=key, data=evidence.encode())
        session.commit()


def stale_model_runs(session: Session, limit: int) -> list[dict[str, Any]]:
    """Retained runs whose current input heads have no stored evidence yet."""
    from backend.workers.access_context import system_access_active

    if not system_access_active() or get_access_principal() is not None:
        raise PermissionError("Model input evidence warm-up requires a reviewed worker")
    return list(_command(session, "stale", limit=limit) or [])


def record_warm_attempt(session: Session, run_id: uuid.UUID) -> None:
    _command(session, "attempt", run=run_id)


def transaction_identity(session: Session) -> tuple[str, int]:
    """The transaction and backend a signed command binds to.

    Reading them never flushes the caller's pending ORM changes into the
    transaction a signed read command decides from. Writers flush at their
    own savepoint.
    """
    with session.no_autoflush:
        transaction, backend = session.execute(
            text("SELECT pg_current_xact_id()::text, pg_backend_pid()")
        ).one()
    return transaction, backend


def _command(
    session: Session,
    command: str,
    *,
    key: InputEvidenceKey | None = None,
    data: str | None = None,
    limit: int | None = None,
    run: uuid.UUID | None = None,
) -> Any:
    principal = get_access_principal()
    tenant = get_tenant_id()
    transaction, backend = transaction_identity(session)
    proof, signature = sign_auth_assertion(
        _AUDIENCE,
        {
            "command": command,
            "actor": principal.principal_id if principal is not None else None,
            "tenant": str(tenant) if tenant is not None else None,
            "project": str(key.project_id) if key else None,
            "digest": key.digest if key else None,
            "source_table": str(key.source_table_id) if key else None,
            "source_transaction": str(key.source_transaction_id) if key else None,
            "current_table": str(key.current_table_id) if key else None,
            "current_transaction": str(key.current_transaction_id) if key else None,
            "limit": limit,
            "run": str(run) if run else None,
            "transaction": transaction,
            "backend": backend,
            "data_sha256": hashlib.sha256(data.encode()).hexdigest() if data is not None else None,
        },
    )
    return session.scalar(
        text("SELECT lodge_model_input_evidence(:p,:s,:d)"),
        {"p": proof, "s": signature, "d": data},
    )


__all__ = [
    "InputEvidence",
    "InputEvidenceKey",
    "load_input_evidence",
    "record_warm_attempt",
    "stale_model_runs",
    "store_input_evidence",
]
