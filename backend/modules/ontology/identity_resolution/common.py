"""Database lookup helpers shared by identity-resolution modules."""

from __future__ import annotations

import logging
import uuid
from datetime import timedelta
from time import monotonic, sleep
from typing import TYPE_CHECKING, Any

from sqlalchemy import func, text
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, col, select

from backend.core.io.postgres_copy import scrub_unstorable, strip_unstorable
from backend.core.ontology.branch_scope import branch_scope_clause
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.identity_resolution import EntityResolutionContract, IdentityNamespace
from backend.modules.ontology.identity_resolution.types import InvalidResolutionContractError

if TYPE_CHECKING:
    from backend.models.knowledge.identity_resolution import EntityResolutionCandidate
    from backend.modules.ontology.identity_resolution.type_scope import TypeCandidateScope

logger = logging.getLogger(__name__)

#: How long a contract writer waits for another transaction's lineage write.
CONTRACT_LINEAGE_LOCK_WAIT = timedelta(minutes=30)
#: Short, because the critical section is one read plus at most one insert.
CONTRACT_LINEAGE_LOCK_POLL = timedelta(milliseconds=100)


def _active_entities(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    entity_type_name: str,
) -> list[Entity]:
    stmt = select(Entity).where(
        col(Entity.project_id) == project_id,
        col(Entity.entity_type) == entity_type_name,
        col(Entity.archived_at).is_(None),
        # Resolution must never mine or merge test-sandbox rows.
        branch_scope_clause(Entity),
    )
    if tenant_id is None:
        stmt = stmt.where(col(Entity.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(Entity.tenant_id) == tenant_id)
    return list(session.exec(stmt))


def _active_entity_count(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    entity_type_name: str,
) -> int:
    stmt = select(func.count(col(Entity.id))).where(
        col(Entity.project_id) == project_id,
        col(Entity.archived_at).is_(None),
        branch_scope_clause(Entity),
    )
    # The wildcard contract governs every type; a literal match on '*' would
    # scope zero entities.
    if entity_type_name != "*":
        stmt = stmt.where(col(Entity.entity_type) == entity_type_name)
    if tenant_id is None:
        stmt = stmt.where(col(Entity.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(Entity.tenant_id) == tenant_id)
    return int(session.exec(stmt).one() or 0)


def _active_entity_count_for_scope(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    scope: TypeCandidateScope,
) -> int:
    if scope.is_empty:
        return 0
    stmt = select(func.count(col(Entity.id))).where(
        col(Entity.project_id) == project_id,
        col(Entity.archived_at).is_(None),
        branch_scope_clause(Entity),
    )
    if scope.all_world:
        if scope.excluded_non_world:
            stmt = stmt.where(col(Entity.entity_type).not_in(scope.excluded_non_world))
    else:
        stmt = stmt.where(col(Entity.entity_type).in_(scope.comparable))
    if tenant_id is None:
        stmt = stmt.where(col(Entity.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(Entity.tenant_id) == tenant_id)
    return int(session.exec(stmt).one() or 0)


def _entities_by_id(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    entity_type_name: str,
    entity_ids: set[uuid.UUID],
    comparable_types: frozenset[str] | None = None,
) -> dict[uuid.UUID, Entity]:
    if not entity_ids:
        return {}
    entities: dict[uuid.UUID, Entity] = {}
    sorted_ids = sorted(entity_ids, key=str)
    lookup_chunk_size = 1_000
    for index in range(0, len(sorted_ids), lookup_chunk_size):
        chunk = tuple(sorted_ids[index : index + lookup_chunk_size])
        stmt = (
            select(Entity)
            .where(col(Entity.id).in_(chunk))
            .where(col(Entity.project_id) == project_id)
            .where(col(Entity.archived_at).is_(None))
            # Even a by-id reference must never pull a test-sandbox row
            # into a live merge decision.
            .where(branch_scope_clause(Entity))
        )
        # When blocking widened to a comparable rigid family, load every
        # in-family type (parish x organization), not just the contract's own
        # type -- otherwise the cross-type endpoint is silently dropped and the
        # pair is skipped as a missing entity.
        if comparable_types is not None:
            stmt = stmt.where(col(Entity.entity_type).in_(comparable_types))
        # The wildcard contract governs every type; a literal match on '*'
        # loads zero entities and silently skips every candidate pair.
        elif entity_type_name != "*":
            stmt = stmt.where(col(Entity.entity_type) == entity_type_name)
        if tenant_id is None:
            stmt = stmt.where(col(Entity.tenant_id).is_(None))
        else:
            stmt = stmt.where(col(Entity.tenant_id) == tenant_id)
        for entity in session.exec(stmt):
            entities[entity.id] = entity
    return entities


def lock_resolution_contract_lineage(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    entity_type_name: str,
) -> None:
    """Own one entity type's contract lineage for the rest of the transaction.

    Every writer mints a version by reading ``max(version)`` and inserting
    ``max + 1``. Concurrently that read-then-insert loses: a burst of tabular
    materialization runs for mappings that share an entity type each read the
    same maximum, and all but one died on
    ``uq_entity_resolution_contract_version`` -- losing a whole run to a
    contract sync that had nothing to reconcile.

    Held until COMMIT, because a waiter that acquired earlier would still read
    the winner's version as uncommitted and mint the same number again. Callers
    therefore take it only once they have read unlocked and believe a write is
    due, and re-read under it; a loser then reuses the version the winner just
    committed instead of stacking a redundant one.

    The key deliberately omits the branch. ``next_contract_version`` numbers
    across branch scopes while ``uq_entity_resolution_contract_version``
    includes ``project_branch_id``, so a branch-scoped lock would not raise at
    all -- Main and a branch would quietly commit the same version, breaking the
    ``version DESC`` ordering that ``active_contract_for_type`` relies on to
    rank a branch's edit above Main's.
    """

    if session.get_bind().dialect.name != "postgresql":
        return
    lock_key = (
        f"entity_resolution_contract:{tenant_id or ''}:{project_id}:"
        f"{entity_type_name.strip().lower()}"
    )
    # Poll a try-lock rather than blocking. The run kinds cap ``lock_timeout``
    # (10s for a materialization), and that ceiling applies to advisory waits
    # too -- so a blocking acquire would just trade the unique violation for a
    # lock timeout that fails the entire materialization run at the same fan-out.
    # Each attempt is a statement, so waiting never idles the transaction.
    #
    # ``no_autoflush`` because the caller reaches here mid-transaction with
    # pending objects, and an autoflush at lock time would write them before
    # the lineage is owned.
    deadline = monotonic() + CONTRACT_LINEAGE_LOCK_WAIT.total_seconds()
    with session.no_autoflush:
        while True:
            acquired = session.execute(
                text("SELECT pg_try_advisory_xact_lock(hashtextextended(:lock_key, 0))"),
                {"lock_key": lock_key},
            ).scalar()
            if acquired:
                return
            if monotonic() >= deadline:
                raise TimeoutError(
                    f"resolution contract lineage {lock_key} still held after "
                    f"{CONTRACT_LINEAGE_LOCK_WAIT.total_seconds():.0f}s"
                )
            sleep(CONTRACT_LINEAGE_LOCK_POLL.total_seconds())


def _active_contract(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    entity_type_name: str,
) -> EntityResolutionContract | None:
    stmt = (
        select(EntityResolutionContract)
        .where(col(EntityResolutionContract.project_id) == project_id)
        .where(col(EntityResolutionContract.entity_type_name) == entity_type_name)
        .where(col(EntityResolutionContract.enabled).is_(True))
        .order_by(col(EntityResolutionContract.version).desc())
        .limit(1)
    )
    if tenant_id is None:
        stmt = stmt.where(col(EntityResolutionContract.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(EntityResolutionContract.tenant_id) == tenant_id)
    return session.exec(stmt).one_or_none()


def _namespace_by_name(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    name: str,
) -> IdentityNamespace | None:
    stmt = select(IdentityNamespace).where(col(IdentityNamespace.name) == name).limit(1)
    if tenant_id is None:
        stmt = stmt.where(col(IdentityNamespace.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(IdentityNamespace.tenant_id) == tenant_id)
    return session.exec(stmt).one_or_none()


def _choose_keeper(
    entity_lookup: dict[uuid.UUID, Entity],
    entity_ids: list[uuid.UUID],
    *,
    contract: EntityResolutionContract,
) -> uuid.UUID:
    _ = contract
    return sorted(
        entity_ids,
        key=lambda entity_id: (
            -(entity_lookup[entity_id].mention_count or 0),
            -len(entity_lookup[entity_id].source_documents or []),
            entity_lookup[entity_id].created_at,
            str(entity_id),
        ),
    )[0]


def _active_entities_any_type(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
) -> list[Entity]:
    stmt = select(Entity).where(
        col(Entity.project_id) == project_id,
        col(Entity.archived_at).is_(None),
        branch_scope_clause(Entity),
    )
    if tenant_id is None:
        stmt = stmt.where(col(Entity.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(Entity.tenant_id) == tenant_id)
    return list(session.exec(stmt))


def _verify_contract_scope(
    contract: EntityResolutionContract,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
) -> None:
    if contract.project_id != project_id or contract.tenant_id != tenant_id or not contract.enabled:
        raise InvalidResolutionContractError("resolution contract is not active for this project")


def _entity_snapshot(entity: Entity | None) -> dict[str, Any]:
    if entity is None:
        return {}
    return {
        "id": str(entity.id),
        "entity_type": entity.entity_type,
        "canonical_name": entity.canonical_name,
        "aliases": list(entity.aliases or []),
        "properties": dict(entity.properties or {}),
        "mention_count": entity.mention_count,
        "source_documents": list(entity.source_documents or []),
    }


def persist_candidates_tolerating_retirement(
    session: Session,
    *,
    candidates: list["EntityResolutionCandidate"],
    run_id: uuid.UUID,
) -> tuple[list["EntityResolutionCandidate"], int]:
    """Flush candidates, dropping any whose entities were retired mid-run.

    Concurrent operator repairs can retire an entity BETWEEN a builder's
    load-time existence check and its persist flush — a remote-scored batch
    stays in flight for minutes, and repair-flywheel accepts run against the
    same graph. Re-verify existence right before the flush and drop
    candidates whose entities were merged away; without this the whole run
    dies on an entities FK IntegrityError for a pair that no longer matters.

    The existence check and the flush are separate statements, so a repair
    can still land between them; the flush runs inside a SAVEPOINT and a FK
    failure re-filters and retries instead of poisoning the transaction.

    Returns ``(persisted, dropped)``.
    """
    # Scanned source material carries NULs that Postgres cannot store in text
    # or jsonb, and one of them fails the whole insert -- which killed a 5h50m
    # organization pass at its commit with the adjudication already paid for.
    # The COPY writer scrubs its own buffer; this path binds jsonb through the
    # ORM and never touches it, so it scrubs here.
    for candidate in candidates:
        candidate.evidence = scrub_unstorable(candidate.evidence)
        candidate.explanation = strip_unstorable(candidate.explanation or "")

    dropped_total = 0
    last_error: IntegrityError | None = None
    for _attempt in range(3):
        candidates, dropped = _split_off_retired_entity_candidates(
            session, candidates=candidates, run_id=run_id
        )
        dropped_total += dropped
        if not candidates:
            return candidates, dropped_total
        try:
            with session.begin_nested():
                session.add_all(candidates)
                session.flush()
            return candidates, dropped_total
        except IntegrityError as exc:
            last_error = exc
    raise last_error  # type: ignore[misc]  # loop always assigns before raising


def _split_off_retired_entity_candidates(
    session: Session,
    *,
    candidates: list["EntityResolutionCandidate"],
    run_id: uuid.UUID,
) -> tuple[list["EntityResolutionCandidate"], int]:
    if not candidates:
        return candidates, 0
    endpoint_ids = sorted(
        {eid for cand in candidates for eid in (cand.source_entity_id, cand.candidate_entity_id)},
        key=str,
    )
    # Raw FK existence, deliberately unscoped: an archived or out-of-scope
    # entity row still satisfies the FK, so a scoped lookup (as in
    # ``_entities_by_id``) would over-drop candidates. Chunk the IN-list to
    # keep statement size bounded, mirroring ``_entities_by_id``.
    lookup_chunk_size = 1_000
    still_present: set[uuid.UUID] = set()
    for index in range(0, len(endpoint_ids), lookup_chunk_size):
        chunk = tuple(endpoint_ids[index : index + lookup_chunk_size])
        still_present.update(session.exec(select(Entity.id).where(col(Entity.id).in_(chunk))).all())
    survivors = [
        cand
        for cand in candidates
        if cand.source_entity_id in still_present and cand.candidate_entity_id in still_present
    ]
    dropped = len(candidates) - len(survivors)
    if dropped:
        logger.info(
            "dropping %d candidate(s) whose entities were retired by "
            "concurrent repairs mid-batch (run=%s)",
            dropped,
            run_id,
        )
    return survivors, dropped
