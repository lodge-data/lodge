"""Review exact claim deltas, then apply them through current guarded writers."""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.modules.permissions.data_access import resolution_claim_sources as source
from backend.modules.permissions.data_access import work
from backend.modules.permissions.data_access.grant_inputs import grant_input_writer
from backend.modules.permissions.data_access.resolution_authority import lock_resolution_authority
from backend.modules.permissions.data_access.resolution_claim_shadow import (
    POLICY_COLUMNS,
    preview_claim_delta,
)
from backend.modules.permissions.data_access.resolution_review_sources import evidence_digest
from backend.modules.permissions.data_access.resolution_review_work import (
    ReviewCancelled,
    ReviewProgress,
    _current,
)
from backend.modules.permissions.data_access.rule_store import RuleConflict

PAGE = 500


def _snapshot(session: Session, review: dict[str, Any]) -> dict[str, Any]:
    value = session.scalar(
        text("SELECT lodge_private.resolution_claim_snapshot(:run)"), {"run": review["run_id"]}
    )
    if value != review["revision_snapshot"]:
        raise RuleConflict("The resolution run or contract changed. Preview the current source.")
    return value


def run_claim_review(
    session: Session,
    item: work.WorkItem,
    review: dict[str, Any],
    open_session: Callable[[], Session],
) -> dict[str, Any]:
    snapshot = _snapshot(session, review)
    branch = snapshot["run"].get("project_branch_id")
    monitor = ReviewProgress(item, open_session)
    with tenant_scope(item.tenant_id), selected_branch_scope(uuid.UUID(branch) if branch else None):
        if item.payload["action"] == "preview":
            return _preview(session, item, review, snapshot, monitor)
        if item.payload["action"] == "apply":
            return _apply(session, item, review, monitor)
        raise RuleConflict("Unknown identifier review action")


def _preview(session, item, review, snapshot, monitor):
    review_id = review["id"]
    session.execute(
        text(
            "UPDATE lodge_private.resolution_input_reviews SET "
            "preview_completed_at=NULL,evidence_digest=NULL WHERE id=:id"
        ),
        {"id": review_id},
    )
    for table in ("resolution_review_changes", "resolution_review_inputs"):
        session.execute(
            text(f"DELETE FROM lodge_private.{table} WHERE review_id=:id"), {"id": review_id}
        )
    if not work.publication_fence(session, item):
        raise ReviewCancelled("The identifier preview no longer owns its lease")
    session.commit()

    def store_inputs(kind, rows):
        _store(
            monitor,
            "resolution_review_inputs",
            kind,
            rows,
            "target_id,facts",
            "(r->>'id')::uuid,r->'facts'",
            "facts=EXCLUDED.facts",
        )

    def store_delta(kind, rows):
        source.capture(session, item.project_id, item.tenant_id, rows, store=store_inputs)
        _store(
            monitor,
            "resolution_review_changes",
            kind,
            rows,
            "target_id,before_row,after_row",
            "(r->>'id')::uuid,nullif(r->'before','null'::jsonb),nullif(r->'after','null'::jsonb)",
            "before_row=EXCLUDED.before_row,after_row=EXCLUDED.after_row",
        )

    count = preview_claim_delta(
        session,
        uuid.UUID(snapshot["run"]["contract_id"]),
        project_id=item.project_id,
        tenant_id=item.tenant_id,
        store=store_delta,
        checkpoint=monitor.checkpoint,
        sources=lambda _: None,
    )
    current = _current(session, item, lock=True)
    _snapshot(session, current)
    digest = evidence_digest(session, review_id)
    if not work.publication_fence(session, item):
        raise ReviewCancelled("The identifier preview no longer owns its lease")
    session.execute(
        text(
            "UPDATE lodge_private.resolution_input_reviews SET "
            "preview_completed_at=now(),input_count=:count,evidence_digest=:digest WHERE id=:id"
        ),
        {"id": review_id, "count": count, "digest": digest},
    )
    return {
        "previewed": True,
        "changes": count,
        "review_id": str(review_id),
        "source_kind": "claims",
    }


def _store(monitor, table, kind, rows, columns, values, update):
    if not rows:
        return
    with monitor.open_session() as control:
        _current(control, monitor.item)
        control.execute(
            text(
                f"INSERT INTO lodge_private.{table}(review_id,target_kind,{columns}) "
                f"SELECT :review,:kind,{values} FROM jsonb_array_elements(CAST(:rows AS jsonb)) r "
                f"ON CONFLICT(review_id,target_kind,target_id) DO UPDATE SET {update}"
            ),
            {
                "review": uuid.UUID(monitor.item.payload["resolution_review_id"]),
                "kind": kind,
                "rows": json.dumps(rows, default=str),
            },
        )
        if not work.publication_fence(control, monitor.item):
            raise ReviewCancelled("The identifier preview no longer owns its lease")
        control.commit()
    monitor.completed += len(rows)
    monitor.checkpoint()


def _apply(session, item, review, monitor):
    if review["approved_at"] is None or review["evidence_digest"] != evidence_digest(
        session, review["id"]
    ):
        raise RuleConflict("Completed, unchanged identifier evidence must be approved first")
    if review["applied_at"] is not None:
        return {"applied": True, "review_id": str(review["id"])}
    lock_resolution_authority(session, item.project_id, review["approved_by"])
    # A retry must not start the original run while its exact proposal publishes.
    session.execute(
        text("SELECT id FROM entity_resolution_runs WHERE id=:id FOR UPDATE"),
        {"id": review["run_id"]},
    )
    session.execute(
        text("SELECT id FROM entity_resolution_contracts WHERE id=:id FOR SHARE"),
        {"id": review["revision_snapshot"]["run"]["contract_id"]},
    )
    _snapshot(session, review)
    source.verify(session, review["id"], monitor.checkpoint)
    processed = 0
    # Namespace definitions produced by the same real builder precede claims.
    for kind in ("namespace", "claim"):
        after = None
        while rows := session.execute(
            text(
                "SELECT target_id,before_row,after_row FROM "
                "lodge_private.resolution_review_changes WHERE review_id=:review "
                "AND target_kind=:kind AND (CAST(:after AS uuid) IS NULL OR target_id>:after) "
                "ORDER BY target_id LIMIT :limit"
            ),
            {"review": review["id"], "kind": kind, "after": after, "limit": PAGE},
        ).all():
            monitor.checkpoint()
            _apply_page(session, item, review, kind, rows)
            processed += len(rows)
            after = rows[-1][0]
            monitor.completed = processed
            monitor.checkpoint()
    lock_resolution_authority(session, item.project_id, review["approved_by"])
    _current(session, item, lock=True)
    if not work.publication_fence(session, item):
        raise ReviewCancelled("The identifier application no longer owns its lease")
    session.execute(
        text("UPDATE lodge_private.resolution_input_reviews SET applied_at=now() WHERE id=:id"),
        {"id": review["id"]},
    )
    _event(session, item, processed)
    return {
        "applied": True,
        "changes": processed,
        "review_id": str(review["id"]),
        "source_kind": "claims",
    }


def _apply_page(session, item, review, kind, rows):
    table = source.TABLES[kind]
    actual = source.facts(session, kind, [row[0] for row in rows], lock=True)
    ignored = set(source.IGNORED)
    for identifier, before, _ in rows:
        if actual.get(identifier) != (
            {k: v for k, v in before.items() if k not in ignored} if before else None
        ):
            raise RuleConflict("An identifier proposal changed. Preview the current source.")
    columns = session.scalars(
        text(
            "SELECT attname FROM pg_attribute WHERE attrelid=CAST(:table AS regclass) "
            "AND attnum>0 AND NOT attisdropped AND NOT attname=ANY(:policy) ORDER BY attnum"
        ),
        {"table": f"public.{table}", "policy": list(POLICY_COLUMNS)},
    ).all()
    quote = session.connection().dialect.identifier_preparer.quote
    names = ",".join(quote(column) for column in columns)
    update = ",".join(
        f"{quote(column)}=EXCLUDED.{quote(column)}" for column in columns if column != "id"
    )

    def write():
        deleted = [identifier for identifier, _, after in rows if after is None]
        if deleted:
            session.execute(
                text(f"DELETE FROM public.{table} WHERE id=ANY(:ids)"), {"ids": deleted}
            )
        additions = [after for _, _, after in rows if after is not None]
        if additions:
            session.execute(
                text(
                    f"INSERT INTO public.{table}({names}) SELECT {names} "
                    f"FROM jsonb_populate_recordset(NULL::public.{table},CAST(:rows AS jsonb)) "
                    f"ON CONFLICT(id) DO UPDATE SET {update}"
                ),
                {"rows": json.dumps(additions)},
            )

    if kind == "claim":
        targets = {
            uuid.UUID(value["entity_id"])
            for _, before, after in rows
            for value in (before, after)
            if value and value.get("entity_id")
        }
        with grant_input_writer(
            session,
            item.project_id,
            review["approved_by"],
            kind="entity",
            target_ids=targets,
            resolution_review_id=review["id"],
        ):
            write()
    else:
        write()


def _event(session, item, count):
    from backend.modules.events.bus import build_domain_event, publish_and_persist
    from backend.modules.ontology.identity_resolution.types import IDENTITY_NAMESPACE_CHANGED_EVENT

    publish_and_persist(
        session,
        build_domain_event(
            tenant_id=item.tenant_id,
            project_id=item.project_id,
            actor_id=item.requested_by,
            verb=IDENTITY_NAMESPACE_CHANGED_EVENT,
            payload={"review_id": item.payload["resolution_review_id"], "changes_applied": count},
        ),
    )
