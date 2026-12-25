"""Leased, cancellable review of complete existing or pinned mapping inputs."""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.modules.assets.types import AssetKind
from backend.modules.permissions.data_access.authority import require
from backend.modules.permissions.data_access.governance_rules import Progress
from backend.modules.permissions.data_access.grant_inputs import persisted_actor
from backend.modules.permissions.data_access.input_approvals import (
    approvable_mapping_sql,
    attest_batch,
    current_approvals,
    input_needs,
    mapping_revision_sql,
)
from backend.modules.permissions.data_access.mapping_input_records import (
    mapping_record_count,
    mapping_record_positions,
)
from backend.modules.permissions.data_access.principal_work import enqueue_principal_refresh
from backend.modules.permissions.data_access.record_counts import estimated_record_count
from backend.modules.permissions.data_access.record_source import (
    ScanPosition,
    record_page_positions,
)
from backend.modules.permissions.data_access.rule_store import (
    RuleConflict,
    RuleNotFound,
    get_rule,
    reads_lineage,
)
from backend.modules.permissions.data_access.work import (
    WorkItem,
    enqueue_rule_reapply,
    set_total,
)

# Records attested, and committed with the resume position, per step.
PAGE = 500


@dataclass(frozen=True)
class _Resume:
    """Where an approval's scan stopped, kept in the job's cursor.

    Each page's attestations commit with this position, so after a lost
    transaction (lock contention defers the job) the next attempt continues
    after the last committed page instead of rescanning every record. A scan
    of a large project takes hours and is deferred far more often than that.
    ``kind`` is the asset kind being scanned, or None once the scan reached
    lineage edges, whose position is ``position.after``.
    """

    kind: str | None
    position: ScanPosition

    def encode(self) -> str:
        return json.dumps({"kind": self.kind, **self.position.to_dict()})

    @staticmethod
    def decode(cursor: str | None) -> _Resume | None:
        if not cursor:
            return None
        data = json.loads(cursor)
        return _Resume(data.get("kind"), ScanPosition.from_dict(data))


def _no_longer_current(session: Session, project_id: uuid.UUID, identifier: uuid.UUID) -> bool:
    """Whether a confirmed approval has since been withdrawn or outdated."""
    rule_id = session.scalar(
        text(
            "SELECT rule_id FROM access_input_approvals WHERE id=:id AND project_id=:p "
            "AND revoked_at IS NULL"
        ),
        {"id": identifier, "p": project_id},
    )
    if rule_id is None:
        return True
    try:
        stored = get_rule(session, project_id, rule_id)
    except RuleNotFound:
        return True
    return not stored.enabled or identifier not in current_approvals(session, stored)


def approve_inputs(session: Session, item: WorkItem, progress: Progress) -> dict[str, Any]:
    """Attest the records an approval covers, then mark it complete.

    A ``reattest`` job runs again for an approval already confirmed, to attest
    records its first run did not cover (migration 0893). The approval stays
    complete as it was; one that is no longer current is left alone.
    """
    assert item.project_id is not None and item.requested_by is not None
    identifier = uuid.UUID(item.payload["approval_id"])
    reattest = bool(item.payload.get("reattest"))
    if reattest and _no_longer_current(session, item.project_id, identifier):
        return {"stale": True, "scanned": 0}

    def current():
        session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(CAST(:p AS text),1963))"),
            {"p": item.project_id},
        )
        approval = (
            session.execute(
                text(
                    "SELECT * FROM access_input_approvals WHERE id=:id AND project_id=:p FOR UPDATE"
                ),
                {"id": identifier, "p": item.project_id},
            )
            .mappings()
            .one()
        )
        stored = get_rule(session, item.project_id, approval["rule_id"])
        if (
            not stored.enabled
            or stored.version != approval["rule_version"]
            or approval["revoked_at"] is not None
            or approval["actor_id"] != item.requested_by
        ):
            raise RuleConflict(
                "The input approval changed. Review the current rule before retrying."
            )
        require(
            session,
            item.project_id,
            persisted_actor(session, item.project_id, item.requested_by),
            input_needs(session, stored),
        )
        if approval["source_kind"] == "mapping":
            matches = session.scalar(
                text(
                    "SELECT public.lodge_mapping_input(review.source_snapshot->'mapping')="
                    "public.lodge_mapping_input(to_jsonb(m)) AND "
                    "review.source_snapshot->'materialization'=to_jsonb(a) "
                    "FROM tabular_ontology_mappings m JOIN asset_materializations a "
                    "ON a.id=:a JOIN access_input_approvals review ON review.id=:review "
                    "WHERE m.id=:m "
                    "AND m.project_id=:p AND "
                    f"{approvable_mapping_sql('m')} "
                    "AND m.status='active' "
                    "AND a.project_id=:p AND a.asset_id=m.datatable_id AND "
                    f"{mapping_revision_sql('m', 'a')}"
                ),
                {
                    "review": identifier,
                    "m": approval["mapping_id"],
                    "a": approval["materialization_id"],
                    "p": item.project_id,
                },
            )
            if not matches:
                raise RuleConflict("The source changed. Request a new approval.")
        live = session.scalar(
            text(
                "SELECT status='running' AND attempts=:attempt AND "
                "lease_until>statement_timestamp() FROM access_work WHERE "
                "id=:id FOR UPDATE"
            ),
            {"id": item.id, "attempt": item.attempts},
        )
        return approval, stored, bool(live)

    approval, stored, live = current()
    if not live:
        return {"cancelled": True, "scanned": item.processed}
    if approval["completed_at"] is not None and not reattest:
        return {"approved": True, "scanned": item.processed}
    kinds = sorted(
        session.scalars(
            text("SELECT unnest(watch_kinds) FROM access_rules WHERE id=:r"), {"r": stored.id}
        )
    )
    scanned_kinds = [
        AssetKind(name)
        for name in kinds
        if AssetKind(name) not in {AssetKind.MODEL_STUDIO, AssetKind.ONTOLOGY_STUDIO}
    ]
    mapping_source = approval["source_kind"] == "mapping"
    set_total(
        session,
        item,
        sum(
            mapping_record_count(session, item.project_id, kind, approval["mapping_id"])
            if mapping_source
            else estimated_record_count(
                session, item.project_id, kind, include_archived=True, include_branches=True
            )
            for kind in scanned_kinds
        ),
    )
    names = [kind.value for kind in scanned_kinds]
    resume = _Resume.decode(item.cursor)
    if resume is not None and resume.kind is not None and resume.kind not in names:
        resume = None  # Unreachable while current() pins the rule version; restart safely.
    # The heartbeat writes the count and the cursor together, so they agree.
    processed = item.processed if resume is not None else 0
    for kind in scanned_kinds:
        name = kind.value
        # Kinds scan in sorted order: skip those a resumed scan already finished.
        if resume is not None and (resume.kind is None or name < resume.kind):
            continue
        approval, stored, live = current()
        if not live:
            return {"cancelled": True, "scanned": item.processed}
        start = resume.position if resume is not None and resume.kind == name else None
        pages = (
            mapping_record_positions(
                session,
                item.project_id,
                kind,
                approval["mapping_id"],
                limit=PAGE,
                start=start,
            )
            if mapping_source
            else record_page_positions(
                session,
                item.project_id,
                kind,
                limit=PAGE,
                for_update=True,
                include_archived=True,
                include_branches=True,
                start=start,
            )
        )
        for page, position in pages:
            approval, stored, live = current()
            if not live:
                return {"cancelled": True, "scanned": item.processed}
            selected = (
                page
                if approval["source_kind"] != "mapping"
                else [
                    record
                    for record in page
                    if str(record.get("source_mapping_id")) == str(approval["mapping_id"])
                ]
            )
            attest_batch(session, identifier, name, selected)
            processed += len(page)
            mark = _Resume(name, position)
            if not progress.step_at(processed, mark.encode()):
                return {"cancelled": True, "scanned": processed}
    # Entity relationships are ordinary registered records. Lineage edges have
    # no project_id; both endpoints must be in this exact project. Only a rule
    # that follows a lineage step reads them, and finding a project's edges
    # walks every edge in the tenant, so a rule that never follows one skips it.
    if approval["source_kind"] != "mapping" and reads_lineage(stored.rule):
        after = resume.position.after if resume is not None and resume.kind is None else None
        while True:
            approval, stored, live = current()
            if not live:
                return {"cancelled": True, "scanned": item.processed}
            page = list(
                session.scalars(
                    text(
                        "SELECT to_jsonb(e)||jsonb_build_object('project_id',:p) FROM "
                        "asset_edges e "
                        "WHERE e.tenant_id IS NOT "
                        "DISTINCT FROM (SELECT tenant_id FROM projects WHERE id=:p) "
                        "AND lodge_private.grant_asset_project(e.upstream_kind,e.upstream_id)=:p "
                        "AND lodge_private.grant_asset_project(e.downstream_kind,"
                        "e.downstream_id)=:p "
                        "AND (CAST(:after AS uuid) IS NULL OR e.id>CAST(:after AS "
                        "uuid)) ORDER BY e.id LIMIT 500 FOR UPDATE"
                    ),
                    {"p": item.project_id, "after": after},
                )
            )
            if not page:
                break
            attest_batch(session, identifier, "asset_edge", page)
            after = uuid.UUID(str(page[-1]["id"]))
            processed += len(page)
            mark = _Resume(None, ScanPosition(after=after))
            if not progress.step_at(processed, mark.encode()):
                return {"cancelled": True, "scanned": processed}
    approval, stored, live = current()
    if not live:
        return {"cancelled": True, "scanned": item.processed}
    if approval["completed_at"] is None:
        session.execute(
            text("UPDATE access_input_approvals SET completed_at=now() WHERE id=:id"),
            {"id": identifier},
        )
    if approval["source_kind"] == "mapping":
        from backend.modules.ontology.projection.materialization_deterministic_failure import (
            release_unapproved_input_hold,
        )

        # Automatic refreshes this mapping's missing approval held may run now.
        release_unapproved_input_hold(session, approval["mapping_id"])
    enqueue_principal_refresh(session, item.project_id)
    # Reclassify records held while their inputs were unapproved.
    enqueue_rule_reapply(session, item.project_id, stored.id, item.requested_by, stored.kind)
    # A re-check says it ran, so a later backfill can tell it from a no-op
    # an older worker returned for the same job (migration 0894).
    return {"approved": True, "scanned": processed} | ({"reattested": True} if reattest else {})
