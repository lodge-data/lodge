"""Durable ownership of fresh outputs before a SQL transaction writes their bytes."""

from __future__ import annotations

import hashlib
import json
import logging
import uuid
from collections.abc import Sequence
from contextvars import copy_context

from sqlalchemy import event, text
from sqlalchemy.engine import Connection
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session as OrmSession
from sqlalchemy.orm import SessionTransaction
from sqlmodel import Session

from backend.core.auth.db_assertions import sign_auth_assertion
from backend.core.middleware.principal_context import get_access_principal
from backend.core.middleware.tenant_context import get_tenant_id

_PENDING = "lodge_durable_object_allocations"
_COMMITTED = "lodge_committed_object_allocations"
logger = logging.getLogger(__name__)


class ObjectAllocation:
    """The cleanup worker can recover ownership even if this process disappears."""

    def __init__(self, session: Session, project_id: uuid.UUID, target_id: uuid.UUID):
        principal = get_access_principal()
        if principal is None:
            from backend.workers.access_context import require_system_access

            require_system_access()
        self.id = uuid.uuid4()
        self.project_id = project_id
        self.target_id = target_id
        self.principal = principal
        self.tenant = (
            get_tenant_id()
            if principal is not None
            else session.scalar(
                text("SELECT tenant_id FROM projects WHERE id=:id"), {"id": project_id}
            )
        )
        binding = session.get_bind()
        self.engine = binding.engine if isinstance(binding, Connection) else binding
        self.scope = copy_context()
        self.owner_backend = session.scalar(text("SELECT pg_backend_pid()"))
        self.owner_transaction = session.scalar(text("SELECT pg_current_xact_id()::text"))
        session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:id,7191))"), {"id": str(self.id)}
        )
        transaction = session.get_nested_transaction() or session.get_transaction()
        if transaction is None:
            raise RuntimeError("Output allocation requires an active SQL transaction")
        session.info.setdefault(_PENDING, {}).setdefault(transaction, []).append(self)

    def _claims(self):
        return {
            "allocation": str(self.id),
            "project": str(self.project_id),
            "target": str(self.target_id),
            "tenant": str(self.tenant) if self.tenant else None,
            "actor": self.principal.principal_id if self.principal else None,
            "principal_kind": self.principal.kind if self.principal else None,
            "owner_transaction": self.owner_transaction,
            "owner_backend": self.owner_backend,
        }

    def register(self, keys: Sequence[str], *, storage_kind: str = "parquet") -> None:
        body = json.dumps(
            [{"key": key, "storage_kind": storage_kind} for key in keys], separators=(",", ":")
        )
        payload, signature = sign_auth_assertion(
            "lodge-db:object-allocations",
            {**self._claims(), "objects_sha256": hashlib.sha256(body.encode()).hexdigest()},
        )
        # This independent transaction must finish before the first external
        # write. Its receiver never takes the publisher's project lock.
        try:
            with Session(self.engine) as registration:
                registration.execute(
                    text("SELECT lodge_register_object_allocations(:payload,:signature,:objects)"),
                    {"payload": payload, "signature": signature, "objects": body},
                )
                registration.commit()
        except DBAPIError as error:
            code = getattr(error.orig, "pgcode", None)
            reason = (
                code if isinstance(code, str) and len(code) == 5 and code.isalnum() else "database"
            )
            raise PermissionError(f"Output allocation refused ({reason})") from None

    def settle(self, committed: bool) -> None:
        payload, signature = sign_auth_assertion(
            "lodge-db:settle-object-allocations", {**self._claims(), "committed": committed}
        )
        with Session(self.engine) as registration:
            registration.execute(
                text("SELECT lodge_settle_object_allocations(:payload,:signature)"),
                {"payload": payload, "signature": signature},
            )
            registration.commit()


@event.listens_for(OrmSession, "after_commit")
def _committed(session: OrmSession) -> None:
    if session.info.get(_PENDING):
        session.info.setdefault(_COMMITTED, set()).add(
            session.get_nested_transaction() or session.get_transaction()
        )


@event.listens_for(OrmSession, "after_transaction_end")
def _settle(session: OrmSession, transaction: SessionTransaction) -> None:
    pending = session.info.get(_PENDING)
    if not pending:
        return
    allocations = pending.pop(transaction, [])
    committed = session.info.get(_COMMITTED, set())
    succeeded = transaction in committed
    committed.discard(transaction)
    if succeeded and transaction.parent is not None:
        pending.setdefault(transaction.parent, []).extend(allocations)
    else:
        for allocation in allocations:
            try:
                allocation.scope.run(allocation.settle, succeeded)
            except Exception:
                # Pre-I/O ownership and the recovery job already committed;
                # lease expiry is sufficient even if settlement cannot reach SQL.
                logger.error("Durable output settlement needs worker recovery: %s", allocation.id)
    if not pending:
        session.info.pop(_PENDING, None)
        session.info.pop(_COMMITTED, None)
