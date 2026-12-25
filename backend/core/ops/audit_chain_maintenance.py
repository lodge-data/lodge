"""Evidence-gated repair for known application-caused audit-chain mutations."""

from __future__ import annotations

import hashlib
import json
import os
import uuid
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from sqlalchemy import text
from sqlmodel import Session, col, select

from backend.core.ops.audit_chain import (
    acquire_chain_lock,
    assign_append_timestamp,
    compute_row_hash,
    normalize_row_timestamps_for_hash,
    read_signed_chain_watermark,
    reset_chain_watermark,
    validate_chain_watermark,
    verify_chain,
)
from backend.core.utils.datetime import to_aware_utc
from backend.models.audit.logs import AuditLog
from backend.models.events.domain_events import DomainEvent
from backend.modules.tenants.lifecycle import TENANT_PURGED_VERB

ACTOR_SET_NULL = "fk_set_null_actor_user_id"
TENANT_STAMP_AFTER_HASH = "tenant_stamped_after_hash"
BOTH_KNOWN_MUTATIONS = "both_known_mutations"
TENANT_PURGE_DELETION = "tenant_purge_deleted_rows"
REPAIR_EVENT_TYPE = "audit.chain.repair"
DELETE_EVENT_TYPES = {"admin.user.delete", "admin.user.deleted"}


#: Transaction-local setting the ``audit_log`` guard trigger (migration 0887)
#: checks before it lets a statement delete rows or rewrite hashed columns.
CHAIN_REPAIR_SETTING = "lodge.audit_chain_repair"
_ALLOW_CHAIN_REWRITES_SQL = text(f"SELECT set_config('{CHAIN_REPAIR_SETTING}', 'on', true)")


def allow_chain_rewrites(session: Session) -> None:
    """Let the current transaction delete or rewrite ``audit_log`` rows.

    The permission ends with the transaction. Only the evidence-gated repair
    below is meant to call this; anything else that needs it is breaking the
    chain the guard exists to protect.
    """
    session.execute(_ALLOW_CHAIN_REWRITES_SQL)


class AuditChainRepairError(RuntimeError):
    """The chain cannot be repaired without discarding unexplained evidence."""


@dataclass(frozen=True)
class ChainIssue:
    row_id: str
    created_at: str
    event_type: str
    stored_prev_hash: Optional[str]
    expected_prev_hash: Optional[str]
    stored_row_hash: Optional[str]
    current_row_hash: str
    classification: Optional[str] = None
    known_variant_hash: Optional[str] = None
    recovered_actor_user_id: Optional[str] = None
    tenant_id: Optional[str] = None


@dataclass(frozen=True)
class PurgeDeletion:
    """Audit rows a recorded ``tenant.purged`` event says it deleted."""

    tenant_id: str
    purged_at: str
    audit_rows_deleted: int


@dataclass(frozen=True)
class ChainAnalysis:
    total_rows: int
    chain_digest: str
    watermark_issue: Optional[str]
    link_issues: tuple[ChainIssue, ...]
    known_mutations: tuple[ChainIssue, ...]
    unexplained_mutations: tuple[ChainIssue, ...]
    purge_explained_links: tuple[ChainIssue, ...] = ()
    purge_deletions: tuple[PurgeDeletion, ...] = ()

    @property
    def purged_rows_missing(self) -> int:
        return sum(deletion.audit_rows_deleted for deletion in self.purge_deletions)

    @property
    def repairable(self) -> bool:
        return (
            self.watermark_issue is None and not self.link_issues and not self.unexplained_mutations
        )

    def as_dict(self) -> dict:
        return {
            "total_rows": self.total_rows,
            "chain_digest": self.chain_digest,
            "repairable": self.repairable,
            "watermark_issue": self.watermark_issue,
            "link_issues": [asdict(issue) for issue in self.link_issues],
            "known_mutations": [asdict(issue) for issue in self.known_mutations],
            "unexplained_mutations": [asdict(issue) for issue in self.unexplained_mutations],
            "purge_explained_links": [asdict(issue) for issue in self.purge_explained_links],
            "purge_deletions": [asdict(deletion) for deletion in self.purge_deletions],
            "purged_rows_missing": self.purged_rows_missing,
        }


@dataclass(frozen=True)
class RepairResult:
    evidence_path: str
    evidence_sha256: str
    rows_rehashed: int
    actor_ids_restored: int
    final_rows: int
    final_hash: str


def _ordered_rows():
    return (
        select(AuditLog)
        .order_by(AuditLog.created_at.asc(), AuditLog.id.asc())
        .execution_options(yield_per=1000)
    )


def _deleted_actor_candidates(session: Session) -> dict[str, tuple[uuid.UUID, ...]]:
    candidates: dict[str, list[uuid.UUID]] = {}
    stmt = select(AuditLog).where(col(AuditLog.event_type).in_(DELETE_EVENT_TYPES))
    for row in session.scalars(stmt):
        if not isinstance(row.details, dict):
            continue
        email = row.details.get("email")
        if not isinstance(email, str) or not email or not row.target_id:
            continue
        try:
            deleted_id = uuid.UUID(row.target_id)
        except ValueError:
            continue
        candidates.setdefault(email, []).append(deleted_id)
    return {email: tuple(ids) for email, ids in candidates.items()}


def _hash_with(row: AuditLog, **updates) -> str:
    candidate = row.model_copy(update=updates)
    return compute_row_hash(candidate.prev_hash, candidate)


def _classify_mutation(
    row: AuditLog,
    deleted_actors: dict[str, tuple[uuid.UUID, ...]],
    *,
    current_hash: str,
) -> ChainIssue:
    recovered_actor: uuid.UUID | None = None
    actor_hash: str | None = None
    if row.actor_user_id is None and row.actor_email:
        for candidate_id in deleted_actors.get(row.actor_email, ()):
            candidate_hash = _hash_with(row, actor_user_id=candidate_id)
            if candidate_hash == row.row_hash:
                recovered_actor = candidate_id
                actor_hash = candidate_hash
                break

    tenant_hash: str | None = None
    if row.tenant_id is not None:
        candidate_hash = _hash_with(row, tenant_id=None)
        if candidate_hash == row.row_hash:
            tenant_hash = candidate_hash

    combined_hash: str | None = None
    combined_actor: uuid.UUID | None = None
    if row.tenant_id is not None and row.actor_user_id is None and row.actor_email:
        for candidate_id in deleted_actors.get(row.actor_email, ()):
            candidate_hash = _hash_with(
                row,
                actor_user_id=candidate_id,
                tenant_id=None,
            )
            if candidate_hash == row.row_hash:
                combined_actor = candidate_id
                combined_hash = candidate_hash
                break

    classification: str | None = None
    variant_hash: str | None = None
    if actor_hash is not None:
        classification = ACTOR_SET_NULL
        variant_hash = actor_hash
    elif tenant_hash is not None:
        classification = TENANT_STAMP_AFTER_HASH
        variant_hash = tenant_hash
    elif combined_hash is not None:
        classification = BOTH_KNOWN_MUTATIONS
        variant_hash = combined_hash
        recovered_actor = combined_actor

    return ChainIssue(
        row_id=str(row.id),
        created_at=row.created_at.isoformat(),
        event_type=row.event_type,
        stored_prev_hash=row.prev_hash,
        expected_prev_hash=row.prev_hash,
        stored_row_hash=row.row_hash,
        current_row_hash=current_hash,
        classification=classification,
        known_variant_hash=variant_hash,
        recovered_actor_user_id=str(recovered_actor) if recovered_actor else None,
        tenant_id=str(row.tenant_id) if row.tenant_id else None,
    )


def _last_repair_at(session: Session) -> Optional[datetime]:
    """When the chain was last re-anchored; purges before it are already absorbed."""
    stmt = (
        select(AuditLog.created_at)
        .where(AuditLog.event_type == REPAIR_EVENT_TYPE)
        .order_by(col(AuditLog.created_at).desc())
        .limit(1)
    )
    return session.exec(stmt).first()


def _tenant_purge_deletions(
    session: Session,
    *,
    since: Optional[datetime],
) -> tuple[PurgeDeletion, ...]:
    """Recorded tenant purges that deleted audit rows, oldest first.

    Purges written before this module's fix counted ``audit_log`` in
    ``expected_per_table`` and then deleted those rows.
    """
    stmt = select(DomainEvent.payload, DomainEvent.emitted_at).where(
        DomainEvent.verb == TENANT_PURGED_VERB
    )
    if since is not None:
        stmt = stmt.where(col(DomainEvent.emitted_at) > since)
    deletions: list[PurgeDeletion] = []
    for raw_payload, emitted_at in session.exec(stmt.order_by(col(DomainEvent.emitted_at).asc())):
        payload = raw_payload if isinstance(raw_payload, dict) else {}
        counts = payload.get("expected_per_table")
        deleted = counts.get("audit_log") if isinstance(counts, dict) else None
        if not isinstance(deleted, int) or isinstance(deleted, bool) or deleted <= 0:
            continue
        deletions.append(
            PurgeDeletion(
                tenant_id=str(payload.get("tenant_id")),
                purged_at=to_aware_utc(emitted_at).isoformat(),
                audit_rows_deleted=deleted,
            )
        )
    return tuple(deletions)


def _any_row_has_hash(session: Session, hashes: set[str]) -> bool:
    stmt = select(AuditLog.id).where(col(AuditLog.row_hash).in_(sorted(hashes))).limit(1)
    return session.exec(stmt).first() is not None


def _explain_purge_gaps(
    session: Session,
    links: list[ChainIssue],
    *,
    total_rows: int,
    head_hash: Optional[str],
) -> Optional[tuple[PurgeDeletion, ...]]:
    """Return the tenant purges that account for every link break, or ``None``.

    Every condition must hold, otherwise the breaks stay unexplained:

    - the signed watermark verifies and still names the walked head, so only
      rows before the head went missing;
    - the rows missing against the watermark equal the audit rows the purges
      recorded deleting since the last repair;
    - every break points at a hash no surviving row carries (a deleted
      predecessor, not a reordered or forged one) and predates the last purge.
    """
    if not links:
        return None
    watermark = read_signed_chain_watermark(session)
    if watermark is None:
        return None
    watermark_rows, watermark_head = watermark
    missing_rows = watermark_rows - total_rows
    if missing_rows <= 0 or watermark_head != head_hash:
        return None
    purges = _tenant_purge_deletions(session, since=_last_repair_at(session))
    if sum(deletion.audit_rows_deleted for deletion in purges) != missing_rows:
        return None
    last_purge_at = datetime.fromisoformat(purges[-1].purged_at)
    dangling: set[str] = set()
    for issue in links:
        if issue.stored_prev_hash is None:
            return None
        if datetime.fromisoformat(issue.created_at) > last_purge_at:
            return None
        dangling.add(issue.stored_prev_hash)
    if _any_row_has_hash(session, dangling):
        return None
    return purges


def analyze_known_mutations(session: Session) -> ChainAnalysis:
    """Classify every chain divergence without changing persistent state."""
    deleted_actors = _deleted_actor_candidates(session)
    digest = hashlib.sha256()
    expected_prev: str | None = None
    total = 0
    links: list[ChainIssue] = []
    known: list[ChainIssue] = []
    unexplained: list[ChainIssue] = []

    for row in session.scalars(_ordered_rows()):
        total += 1
        digest.update(
            json.dumps(
                {
                    "created_at": row.created_at.isoformat(),
                    "id": str(row.id),
                    "prev_hash": row.prev_hash,
                    "row_hash": row.row_hash,
                },
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")
        )
        if row.prev_hash != expected_prev:
            links.append(
                ChainIssue(
                    row_id=str(row.id),
                    created_at=row.created_at.isoformat(),
                    event_type=row.event_type,
                    stored_prev_hash=row.prev_hash,
                    expected_prev_hash=expected_prev,
                    stored_row_hash=row.row_hash,
                    current_row_hash=compute_row_hash(row.prev_hash, row),
                    tenant_id=str(row.tenant_id) if row.tenant_id else None,
                )
            )

        current_hash = compute_row_hash(row.prev_hash, row)
        if current_hash != row.row_hash:
            issue = _classify_mutation(
                row,
                deleted_actors,
                current_hash=current_hash,
            )
            if issue.classification is None:
                unexplained.append(issue)
            else:
                known.append(issue)
        expected_prev = row.row_hash

    purges = _explain_purge_gaps(session, links, total_rows=total, head_hash=expected_prev)
    explained = purges is not None
    return ChainAnalysis(
        total_rows=total,
        chain_digest=digest.hexdigest(),
        watermark_issue=None
        if explained
        else validate_chain_watermark(
            session,
            total_rows=total,
            latest_hash=expected_prev,
            require_signed=True,
        ),
        link_issues=() if explained else tuple(links),
        known_mutations=tuple(known),
        unexplained_mutations=tuple(unexplained),
        purge_explained_links=tuple(
            replace(issue, classification=TENANT_PURGE_DELETION) for issue in links
        )
        if explained
        else (),
        purge_deletions=purges or (),
    )


def _write_evidence(path: Path, analysis: ChainAnalysis) -> str:
    payload = {
        "schema_version": 1,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "analysis": analysis.as_dict(),
    }
    encoded = json.dumps(
        payload,
        ensure_ascii=False,
        indent=2,
        sort_keys=True,
    ).encode("utf-8")
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "wb") as evidence_file:
        evidence_file.write(encoded)
        evidence_file.flush()
        os.fsync(evidence_file.fileno())
    return hashlib.sha256(encoded).hexdigest()


def repair_known_mutations(
    session: Session,
    *,
    evidence_path: Path,
    accepted_tenant_purges: frozenset[str] = frozenset(),
) -> RepairResult:
    """Repair only fully explained chain mutations in one locked transaction.

    Rows deleted by a recorded tenant purge cannot be restored. ``tenant.purged``
    domain events are not signed, so the operator names every purge they have
    checked against independent records in ``accepted_tenant_purges``; a purge
    the operator did not name refuses the repair. The repair
    relinks the survivors across each gap, and the evidence file plus the
    repair event name every purge and every relinked row.
    """
    acquire_chain_lock(session)
    analysis = analyze_known_mutations(session)
    if not analysis.repairable:
        raise AuditChainRepairError(
            "refusing repair: chain contains a watermark failure, link breaks, "
            "or unexplained payload mutations"
        )
    if not analysis.known_mutations and not analysis.purge_explained_links:
        raise AuditChainRepairError("refusing repair: chain has no known mutations")
    unaccepted = sorted(
        {deletion.tenant_id for deletion in analysis.purge_deletions} - accepted_tenant_purges
    )
    if unaccepted:
        raise AuditChainRepairError(
            "refusing repair: tenant purges not accepted by the operator: " + ", ".join(unaccepted)
        )

    evidence_sha256 = _write_evidence(evidence_path, analysis)
    allow_chain_rewrites(session)
    recovered_actors = {
        uuid.UUID(issue.row_id): uuid.UUID(issue.recovered_actor_user_id)
        for issue in analysis.known_mutations
        if issue.recovered_actor_user_id is not None
    }

    previous_hash: str | None = None
    previous_row: AuditLog | None = None
    total_rows = 0
    rows_rehashed = 0
    actor_ids_restored = 0
    for row in session.scalars(_ordered_rows()):
        total_rows += 1
        recovered_actor = recovered_actors.get(row.id)
        if recovered_actor is not None and row.actor_user_id != recovered_actor:
            row.actor_user_id = recovered_actor
            actor_ids_restored += 1
        new_hash = compute_row_hash(previous_hash, row)
        if row.prev_hash != previous_hash or row.row_hash != new_hash:
            row.prev_hash = previous_hash
            row.row_hash = new_hash
            rows_rehashed += 1
            session.add(row)
        previous_hash = new_hash
        previous_row = row
        if total_rows % 1000 == 0:
            session.flush()

    reset_chain_watermark(
        session,
        total_rows=total_rows,
        latest_hash=previous_hash,
    )

    repair_event = AuditLog(
        event_type=REPAIR_EVENT_TYPE,
        outcome="success",
        target_type="audit_log",
        details={
            "evidence_sha256": evidence_sha256,
            "known_mutations": len(analysis.known_mutations),
            "actor_ids_restored": actor_ids_restored,
            "rows_rehashed": rows_rehashed,
            "purge_relinked_rows": [issue.row_id for issue in analysis.purge_explained_links],
            "purged_rows_missing": analysis.purged_rows_missing,
            "tenant_purges": [asdict(deletion) for deletion in analysis.purge_deletions],
        },
    )
    assign_append_timestamp(repair_event, previous_row)
    normalize_row_timestamps_for_hash(repair_event)
    repair_event.prev_hash = previous_hash
    repair_event.row_hash = compute_row_hash(previous_hash, repair_event)
    session.add(repair_event)
    reset_chain_watermark(
        session,
        total_rows=total_rows + 1,
        latest_hash=repair_event.row_hash,
    )
    session.flush()

    verified = verify_chain(session)
    if not verified.ok:
        session.rollback()
        raise AuditChainRepairError(
            f"repaired chain did not verify: {verified.first_tamper_reason}"
        )
    session.commit()

    from backend.core.ops.audit_streaming import enqueue_delivery

    enqueue_delivery(str(repair_event.id), session)
    return RepairResult(
        evidence_path=str(evidence_path),
        evidence_sha256=evidence_sha256,
        rows_rehashed=rows_rehashed,
        actor_ids_restored=actor_ids_restored,
        final_rows=verified.total_rows,
        final_hash=repair_event.row_hash,
    )


__all__ = [
    "ACTOR_SET_NULL",
    "AuditChainRepairError",
    "BOTH_KNOWN_MUTATIONS",
    "CHAIN_REPAIR_SETTING",
    "ChainAnalysis",
    "PurgeDeletion",
    "RepairResult",
    "TENANT_PURGE_DELETION",
    "TENANT_STAMP_AFTER_HASH",
    "allow_chain_rewrites",
    "analyze_known_mutations",
    "repair_known_mutations",
]
