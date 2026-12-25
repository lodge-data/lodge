"""Pinned raw-row input reviews with existing governance progress and cancellation."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.middleware.principal_context import get_access_principal
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.tables.data_tables import DataTable
from backend.modules.permissions.data_access import authority, work
from backend.modules.permissions.data_access.admin_writes import (
    authorize_admin_read,
    authorize_admin_transaction,
)
from backend.modules.permissions.data_access.governance_rules import Progress
from backend.modules.permissions.data_access.rule_store import RuleConflict, get_rule, parse_rule
from backend.modules.permissions.data_access.table_row_access import _rewrite
from backend.modules.permissions.data_access.table_row_authority import require_row_administrator
from backend.workers.access_context import require_system_access


def list_table_row_review_sources(
    session: Session, project_id: uuid.UUID, rule_id: uuid.UUID
) -> list[dict[str, Any]]:
    """Admit exact held-source metadata after the API's ordinary project gates."""
    try:
        return _review_sources(session, project_id, rule_id)
    except DBAPIError as exc:
        if getattr(exc.orig, "pgcode", None) == "42501":
            raise PermissionError("The table review source is no longer available") from exc
        raise


def _review_sources(
    session: Session, project_id: uuid.UUID, rule_id: uuid.UUID
) -> list[dict[str, Any]]:
    principal = get_access_principal()
    if principal is None or principal.kind != "user":
        raise PermissionError("Table row review requires its current initiating person")
    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(CAST(:p AS text),1963))"),
        {"p": project_id},
    )
    actor_id = uuid.UUID(principal.principal_id)
    actor = require_row_administrator(session, project_id, actor_id)
    authorize_admin_read(session, project_id, actor_id)
    stored = get_rule(session, project_id, rule_id)
    needs = authority.needs_of(session, project_id, stored.rule)
    needs.update(
        authority.Need(authority.Action.REMOVE, n.dimension_id, n.key_id) for n in list(needs)
    )
    authority.require(session, project_id, actor, needs)
    current = session.execute(
        text(
            "SELECT version,encode(digest(definition::text,'sha256'),'hex') AS digest "
            "FROM access_rules WHERE project_id=:p AND id=:r"
        ),
        {"p": project_id, "r": rule_id},
    ).one()
    if current.version != stored.version:
        raise RuleConflict("The row rule changed; reload before review")
    authorize_admin_transaction(
        session,
        project_id,
        actor_id,
        operation="rules",
        targets=[f"row-review:{rule_id}:{current.version}:{current.digest}"],
    )
    return [
        dict(row)
        for row in session.execute(
            text("SELECT * FROM lodge_table_row_review_sources(:p,:r)"),
            {"p": project_id, "r": rule_id},
        ).mappings()
    ]


def enqueue_table_row_review(
    session: Session,
    project_id: uuid.UUID,
    table_id: uuid.UUID,
    expected_transaction_id: uuid.UUID | None,
    actor_id: uuid.UUID,
    *,
    rule_id: uuid.UUID,
    expected_rule_version: int,
) -> dict[str, Any]:
    principal = get_access_principal()
    if principal is None or principal.kind != "user" or principal.principal_id != str(actor_id):
        raise PermissionError("A row review must belong to its authenticated initiating person")
    actor = require_row_administrator(session, project_id, actor_id)
    authorize_admin_read(session, project_id, actor_id)
    stored = get_rule(session, project_id, rule_id)
    if stored.version != expected_rule_version:
        raise RuleConflict("The row rule changed; reload before review")
    authority.require(
        session, project_id, actor, authority.needs_of(session, project_id, stored.rule)
    )
    authorize_admin_transaction(
        session, project_id, actor_id, operation="rules", targets=[str(rule_id)]
    )
    identifier = session.scalar(
        text("SELECT lodge_request_table_row_review(:p,:t,:tx,:r,:v)"),
        {
            "p": project_id,
            "t": table_id,
            "tx": expected_transaction_id,
            "r": rule_id,
            "v": expected_rule_version,
        },
    )
    job = work.get_job(session, project_id, identifier)
    if job is None:
        raise RuntimeError("The row review was not queued")
    return job


def approve_table_rows(session: Session, item: work.WorkItem, progress: Progress) -> dict[str, Any]:
    require_system_access()
    if item.project_id is None or item.requested_by is None or progress.fence is None:
        raise PermissionError("A row review requires its persisted initiator and worker lease")
    review = (
        session.execute(
            text(
                "SELECT * FROM lodge_private.table_row_reviews WHERE id=:id AND project_id=:p "
                "AND job_id=:job AND actor_id=:actor FOR UPDATE"
            ),
            {
                "id": uuid.UUID(item.payload["table_row_review_id"]),
                "p": item.project_id,
                "job": item.id,
                "actor": item.requested_by,
            },
        )
        .mappings()
        .one_or_none()
    )
    if review is None:
        raise PermissionError("The exact table row review is unavailable")
    if not progress.fence():
        return {"cancelled": True, "scanned": item.processed}
    if review["completed_at"] is not None:
        return {"approved": True, "scanned": item.processed}
    stored = get_rule(session, item.project_id, review["rule_id"])
    snapshot = session.scalar(
        text("SELECT lodge_private.table_row_source_snapshot(:t)"), {"t": review["table_id"]}
    )
    if (
        not stored.enabled
        or stored.version != review["rule_version"]
        or stored.rule != parse_rule(review["rule_definition"])
        or snapshot != review["source_snapshot"]
    ):
        raise RuleConflict("The table source or row rule changed; request a new review")
    table = session.get(DataTable, review["table_id"])
    if table is None:
        raise RuleConflict("The reviewed table is no longer available")
    with selected_branch_scope(table.project_branch_id):
        result = _rewrite(session, item.project_id, table.id, stored.id, stored, progress)
    if not result.get("cancelled"):
        session.execute(
            text(
                "UPDATE lodge_private.table_row_reviews SET completed_at=now(),"
                "completed_transaction_id=:tx WHERE id=:id"
            ),
            {"tx": table.live_transaction_id, "id": review["id"]},
        )
    return {**result, "approved": not result.get("cancelled", False)}
