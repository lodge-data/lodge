"""Database helpers for one-shot ontology CLI commands."""

from __future__ import annotations

import argparse
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from sqlalchemy.exc import OperationalError
from sqlalchemy.pool import NullPool
from sqlmodel import Session, create_engine, select

from backend.config import settings
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.access.users import User
from backend.models.registry import register_models


def create_ontology_cli_engine():
    """Return a sync engine that does not reserve an idle connection pool.

    Every runtime model is registered first: a one-shot command imports only
    the models it names, and the ORM cannot resolve their foreign keys (to
    ``asset_materializations`` and the rest) until the whole registry loads.
    """

    register_models()
    return create_engine(
        settings.database_url.replace("+asyncpg", ""),
        pool_pre_ping=True,
        poolclass=NullPool,
    )


@contextmanager
def operator_scope(actor: User, tenant_id: uuid.UUID | None) -> Iterator[None]:
    """Act as ``actor``: every statement is stamped with their identity."""

    with (
        tenant_scope(tenant_id),
        selected_branch_scope(None),
        principal_scope(
            AccessPrincipal(
                "user", str(actor.id), system_admin=actor.is_admin and actor.tenant_id is None
            )
        ),
    ):
        yield


def operator_by_email(engine: Any, email: str, parser: argparse.ArgumentParser) -> User:
    """The person a command acts as, or a usage error naming the unknown address."""

    with Session(engine) as session:
        actor = session.exec(select(User).where(User.email == email)).one_or_none()
    if actor is None:
        parser.error(f"no user with email {email!r}")
    return actor


def connection_capacity_error_payload(exc: OperationalError) -> dict[str, Any] | None:
    """Return an operator-readable payload for saturated Postgres connection pools."""

    message = str(getattr(exc, "orig", exc))
    normalized = message.lower()
    if (
        "too many clients already" not in normalized
        and "remaining connection slots are reserved" not in normalized
    ):
        return None
    return {
        "status": "error",
        "error": "database_connection_capacity_exhausted",
        "message": (
            "Postgres has no available connection slots. Retry after active crawls, "
            "workers, or dev servers release connections."
        ),
    }
