"""Run a token- or signature-authenticated request as the person it acts for."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Literal

from sqlalchemy import text
from sqlmodel import Session

from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope


@contextmanager
def service_endpoint_scope(
    session: Session, kind: Literal["connector", "trigger"], endpoint_id: uuid.UUID
) -> Iterator[None]:
    """Read and write as the owner of a connector's project, or of a trigger's pipeline.

    These requests carry no signed-in person, and row security shows a request
    without one nothing. The scope only decides whose access applies: the caller
    must still verify the token or signature before it returns or stores
    anything. An unknown endpoint, or one with no owner, keeps no access.
    """
    row = session.execute(
        text("SELECT tenant_id, actor_id FROM lodge_service_endpoint(:kind, :id)"),
        {"kind": kind, "id": endpoint_id},
    ).one_or_none()
    if row is None or row.actor_id is None:
        with principal_scope(None):
            yield
        return
    with (
        tenant_scope(row.tenant_id),
        principal_scope(AccessPrincipal("user", str(row.actor_id))),
    ):
        yield


__all__ = ["service_endpoint_scope"]
