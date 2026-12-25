"""Transaction-bound proof of the project gate preceding shared binary reads."""

import json
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone

from sqlalchemy import text

from backend.core.auth.db_assertions import sign_auth_assertion
from backend.core.middleware.principal_context import get_access_principal
from backend.core.middleware.tenant_context import get_tenant_id
from backend.core.ontology.branch_scope import current_project_branch_id

_admitted_project: ContextVar[uuid.UUID | None] = ContextVar("network_binary_project", default=None)


@contextmanager
def binary_project_read_scope(
    project_id: uuid.UUID, capabilities: frozenset[str]
) -> Iterator[None]:
    if "ontology.data.read" not in capabilities:
        raise PermissionError("Packed graph reader is unavailable")
    token = _admitted_project.set(project_id)
    try:
        yield
    finally:
        _admitted_project.reset(token)


def _branch_may_read(projection_branch_id: uuid.UUID | None) -> bool:
    """The checked-out branch reads its own projection, else Main's.

    This mirrors ``load_network_graph_projection``: a branch without a
    projection of its own renders Main's. A sibling branch's projection, which
    can carry that branch's coordinates, is never readable, and Main never
    reads a branch's.
    """

    return projection_branch_id is None or projection_branch_id == current_project_branch_id()


def prepare_binary_read(session, projection) -> None:
    from backend.core.network.projections.gated_counts import project_has_record_access

    if not project_has_record_access(session, projection.project_id):
        return
    if not session.scalar(text("SELECT row_security_active('public.entities')")):
        return
    principal = get_access_principal()
    if principal is None:
        # The receiver itself permits only an actual owner/BYPASSRLS worker.
        return
    if projection.tenant_id != get_tenant_id() or not _branch_may_read(
        projection.project_branch_id
    ):
        raise PermissionError("Packed graph scope changed")
    transaction = session.scalar(text("SELECT pg_current_xact_id()::text"))
    key = (projection.id, transaction, principal.kind, principal.principal_id)
    previous = session.info.get("_network_binary_read_authority")
    if previous and previous[0] == key and previous[1] > datetime.now(timezone.utc).timestamp() + 1:
        return
    if _admitted_project.get() != projection.project_id:
        # Direct application readers use the same live role resolver as HTTP.
        from backend.core.authz.resolver import resolve_project_authz
        from backend.models.access.users import User

        user = (
            session.get(User, uuid.UUID(principal.principal_id))
            if principal.kind == "user"
            else None
        )
        authz = resolve_project_authz(session, projection.project_id, user)
        if authz is None or not authz.can("ontology.data.read"):
            raise PermissionError("Packed graph reader is unavailable")
    payload, signature = sign_auth_assertion(
        "lodge-db:network-binary-read",
        {
            "projection": str(projection.id),
            "project": str(projection.project_id),
            "tenant": str(projection.tenant_id) if projection.tenant_id else None,
            "branch": str(projection.project_branch_id) if projection.project_branch_id else None,
            "transaction": transaction,
            "kind": principal.kind,
            "actor": principal.principal_id,
        },
    )
    session.execute(
        text("SELECT lodge_authorize_network_binary_read(:payload,:signature)"),
        {"payload": payload, "signature": signature},
    )
    session.info["_network_binary_read_authority"] = (key, json.loads(payload)["exp"])
