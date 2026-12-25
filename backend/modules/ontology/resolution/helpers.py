"""Private helpers for the ontology resolution decision service."""

from __future__ import annotations

import uuid
from typing import Any, Iterable

from sqlalchemy import case, or_, update
from sqlmodel import Session, col, select

from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.entity_document_contributions import EntityDocumentContribution
from backend.models.knowledge.entity_profiles import EntityProfile
from backend.models.knowledge.entity_resolution_decisions import (
    RESOLUTION_DECISION_ACCEPTED,
    RESOLUTION_DECISION_PROPOSED,
    RESOLUTION_DECISION_REJECTED,
    RESOLUTION_DECISION_SUPERSEDED,
    EntityMergeHistory,
    EntityResolutionDecision,
)
from backend.models.knowledge.identity_resolution import (
    EntityResolutionContract,
    EntityResolutionRun,
)
from backend.models.knowledge.ontology_entity_contributions import OntologyEntityContribution
from backend.models.knowledge.ontology_property_provenance import OntologyPropertyProvenance
from backend.modules.ontology.asset_contracts.types import (
    ENTITY_RESOLUTION_CONTRACT_WILDCARD,
)


def decision_for_pair(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    entity_type_name: str,
    pair_key: str,
) -> EntityResolutionDecision | None:
    """Find the decision governing one entity pair.

    Decisions live in two keyspaces (the unique key includes
    ``entity_type_name``): automated wildcard-contract runs stamp rows with
    '*', while manual paths historically stamped the concrete type. Both are
    searched so the already-decided guards hold regardless of which path
    recorded the outcome; when both keyspaces hold a row, terminal outcomes
    win (accepted, then protected-rejected), then the concrete-type row.
    """

    return decisions_for_pairs(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        entity_type_name=entity_type_name,
        pair_keys=[pair_key],
    ).get(pair_key)


def decisions_for_pairs(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    entity_type_name: str,
    pair_keys: Iterable[str],
) -> dict[str, EntityResolutionDecision]:
    """The governing decision of each pair that has one, in one query (``decision_for_pair``)."""

    keys = sorted(set(pair_keys))
    if not keys:
        return {}
    stmt = (
        select(EntityResolutionDecision)
        .where(col(EntityResolutionDecision.project_id) == project_id)
        .where(
            col(EntityResolutionDecision.entity_type_name).in_(
                {entity_type_name, ENTITY_RESOLUTION_CONTRACT_WILDCARD}
            )
        )
        .where(col(EntityResolutionDecision.pair_key).in_(keys))
    )
    stmt = tenant_filter(stmt, EntityResolutionDecision, tenant_id)

    def rank(decision: EntityResolutionDecision) -> tuple[int, int]:
        # A protected rejection is an operator correction and must govern the
        # pair even when a legacy sibling keyspace still contains an accepted
        # row. Otherwise the accepted twin silently re-opens the repaired edge.
        if decision.status == RESOLUTION_DECISION_REJECTED and decision.protected:
            outcome = 0
        elif decision.status == RESOLUTION_DECISION_ACCEPTED:
            outcome = 1
        else:
            outcome = 2
        return (outcome, 0 if decision.entity_type_name == entity_type_name else 1)

    governing: dict[str, EntityResolutionDecision] = {}
    for decision in session.scalars(stmt).all():
        current = governing.get(decision.pair_key)
        if current is None or rank(decision) < rank(current):
            governing[decision.pair_key] = decision
    return governing


def governing_decision_keyspace(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    entity_type_name: str,
) -> str:
    """The ``entity_type_name`` keyspace new decisions are written under.

    Mirrors resolution dispatch: an enabled concrete contract keeps the
    concrete keyspace; otherwise an enabled wildcard ('*') contract governs
    and manual decisions join the automated rows under '*' so the pair-unique
    constraint stays a single keyspace going forward. Ungoverned projects
    keep the concrete type.
    """

    stmt = (
        select(EntityResolutionContract.entity_type_name)
        .where(col(EntityResolutionContract.project_id) == project_id)
        .where(
            col(EntityResolutionContract.entity_type_name).in_(
                {entity_type_name, ENTITY_RESOLUTION_CONTRACT_WILDCARD}
            )
        )
        .where(col(EntityResolutionContract.enabled).is_(True))
    )
    stmt = tenant_filter(stmt, EntityResolutionContract, tenant_id)
    contract_types = set(session.exec(stmt).all())
    if entity_type_name in contract_types:
        return entity_type_name
    if ENTITY_RESOLUTION_CONTRACT_WILDCARD in contract_types:
        return ENTITY_RESOLUTION_CONTRACT_WILDCARD
    return entity_type_name


def list_merge_history_records(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    decision_id: uuid.UUID | None = None,
    limit: int = 100,
) -> list[EntityMergeHistory]:
    if project_id is None:
        raise ValueError("project_id is required for ontology merge history")
    stmt = select(EntityMergeHistory).order_by(
        col(EntityMergeHistory.merged_at).desc(),
        col(EntityMergeHistory.id).desc(),
    )
    stmt = tenant_filter(stmt, EntityMergeHistory, tenant_id)
    if decision_id is not None:
        stmt = stmt.where(col(EntityMergeHistory.decision_id) == decision_id)
    stmt = stmt.where(col(EntityMergeHistory.project_id) == project_id)
    return list(session.scalars(stmt.limit(limit)).all())


def merged_member_names(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    entity_id: uuid.UUID,
    max_depth: int = 5,
    max_names: int = 50,
) -> list[str]:
    """Names this canonical entity has absorbed through merges.

    Walks the merge-history chain breadth-first (a retired entity may
    itself have absorbed earlier merges), collecting retired canonical
    names and aliases from the point-in-time snapshots. Depth and size
    are bounded so pathological chains cannot blow up the entity view.
    """

    names: list[str] = []
    seen_names: set[str] = set()
    seen_entities = {entity_id}
    frontier = [entity_id]
    for _ in range(max_depth):
        if not frontier or len(names) >= max_names:
            break
        # Retired intermediates are deleted, which SET-NULLs their
        # keeper_entity_id on older records — the keeper snapshot's id is
        # the durable link for those levels.
        stmt = select(EntityMergeHistory).where(
            or_(
                col(EntityMergeHistory.keeper_entity_id).in_(frontier),
                EntityMergeHistory.keeper_entity_snapshot_before["id"].astext.in_(
                    [str(value) for value in frontier]
                ),
            ),
            col(EntityMergeHistory.project_id) == project_id,
        )
        stmt = tenant_filter(stmt, EntityMergeHistory, tenant_id)
        records = list(session.scalars(stmt).all())
        frontier = []
        for record in records:
            if record.retired_entity_id in seen_entities:
                continue
            seen_entities.add(record.retired_entity_id)
            frontier.append(record.retired_entity_id)
            snapshot = record.retired_entity_snapshot_before or {}
            candidates = [str(snapshot.get("canonical_name") or "")]
            aliases = snapshot.get("aliases") or []
            if isinstance(aliases, list):
                candidates.extend(str(alias) for alias in aliases)
            for name in candidates:
                cleaned = name.strip()
                key = cleaned.lower()
                if cleaned and key not in seen_names and len(names) < max_names:
                    seen_names.add(key)
                    names.append(cleaned)
    return names


def supersede_open_decisions(
    session: Session,
    *,
    where: list[Any],
    retired_entity_id: Any,
    actor_id: uuid.UUID | None,
    note: str,
) -> int:
    """Set-based core for every supersede path: one UPDATE, no per-row loop.

    ``where`` narrows which PROPOSED decisions close; ``retired_entity_id``
    may be a literal id or a SQL expression (the sweep passes a CASE choosing
    the inactive endpoint). Callers that re-read decisions do so from the DB,
    so no ORM synchronization is paid here.

    Scoping is the CALLER's contract: this core applies exactly the given
    predicates, so every caller must pass tenant/project scoping (the sweep)
    or identifiers already scoped upstream (the accepted-merge hook's entity
    and decision ids). An empty ``where`` would close every proposed decision
    across all tenants, so it is rejected outright.
    """

    if not where:
        raise ValueError("supersede_open_decisions requires at least one predicate")
    stmt = (
        update(EntityResolutionDecision)
        .where(col(EntityResolutionDecision.status) == RESOLUTION_DECISION_PROPOSED)
        .where(*where)
        .values(
            status=RESOLUTION_DECISION_SUPERSEDED,
            protected=False,
            retired_entity_id=retired_entity_id,
            decided_by=actor_id,
            decided_at=utcnow(),
            decision_note=note,
        )
        .execution_options(synchronize_session=False)
    )
    result = session.execute(stmt)
    return int(getattr(result, "rowcount", 0) or 0)


def supersede_open_decisions_for_retired_entity(
    session: Session,
    *,
    retired_entity_id: uuid.UUID,
    accepted_decision_id: uuid.UUID,
    actor_id: uuid.UUID | None,
) -> None:
    supersede_open_decisions(
        session,
        where=[
            col(EntityResolutionDecision.id) != accepted_decision_id,
            or_(
                col(EntityResolutionDecision.source_entity_id) == retired_entity_id,
                col(EntityResolutionDecision.candidate_entity_id) == retired_entity_id,
            ),
        ],
        retired_entity_id=retired_entity_id,
        actor_id=actor_id,
        note="superseded by accepted merge",
    )


def supersede_open_decisions_for_inactivated_entities(
    session: Session,
    *,
    entity_ids: Iterable[uuid.UUID],
    note: str,
) -> int:
    """Close open decisions whose endpoint was archived outside a merge.

    Every write site that inactivates entities (materialization cleanup,
    document-contribution retraction, connector purge) must call this so the
    review queue never shows pairs against dead endpoints between page-load
    sweeps. One set-based UPDATE; empty input is a no-op.
    """
    ids = [entity_id for entity_id in entity_ids if entity_id is not None]
    if not ids:
        return 0
    return supersede_open_decisions(
        session,
        where=[
            or_(
                col(EntityResolutionDecision.source_entity_id).in_(ids),
                col(EntityResolutionDecision.candidate_entity_id).in_(ids),
            ),
        ],
        # record which endpoint died; source wins when both did (sweep parity)
        retired_entity_id=case(
            (
                col(EntityResolutionDecision.source_entity_id).in_(ids),
                col(EntityResolutionDecision.source_entity_id),
            ),
            else_=col(EntityResolutionDecision.candidate_entity_id),
        ),
        actor_id=None,
        note=note,
    )


def supersede_open_decisions_from_older_contracts(
    session: Session,
    *,
    run: EntityResolutionRun,
) -> int:
    """Close automated proposals made obsolete by an exhausted newer frontier.

    Once the current contract reaches a clean final frontier, pending proposals
    from older immutable contracts in the same entity-type lane are no longer
    actionable under its blocking and scoring policy. A wildcard contract owns
    every lane; a concrete contract only owns prior runs for that concrete type.
    Decisions without a source run are operator/product proposals and are left
    alone.
    """

    if run.contract_id is None:
        return 0
    current_contract = session.get(EntityResolutionContract, run.contract_id)
    if (
        current_contract is None
        or not current_contract.enabled
        or current_contract.tenant_id != run.tenant_id
        or current_contract.project_id != run.project_id
    ):
        return 0

    older_run_ids = (
        select(EntityResolutionRun.id)
        .join(
            EntityResolutionContract,
            col(EntityResolutionContract.id) == col(EntityResolutionRun.contract_id),
        )
        .where(
            col(EntityResolutionRun.project_id) == run.project_id,
            col(EntityResolutionRun.contract_id) != run.contract_id,
            col(EntityResolutionContract.tenant_id) == run.tenant_id,
            col(EntityResolutionContract.project_id) == run.project_id,
            col(EntityResolutionContract.enabled).is_(False),
        )
    )
    if run.entity_type_name != "*":
        older_run_ids = older_run_ids.where(
            col(EntityResolutionRun.entity_type_name) == run.entity_type_name
        )
    if run.tenant_id is None:
        older_run_ids = older_run_ids.where(col(EntityResolutionRun.tenant_id).is_(None))
    else:
        older_run_ids = older_run_ids.where(col(EntityResolutionRun.tenant_id) == run.tenant_id)
    decision_tenant_clause = (
        col(EntityResolutionDecision.tenant_id).is_(None)
        if run.tenant_id is None
        else col(EntityResolutionDecision.tenant_id) == run.tenant_id
    )
    return supersede_open_decisions(
        session,
        where=[
            col(EntityResolutionDecision.project_id) == run.project_id,
            decision_tenant_clause,
            col(EntityResolutionDecision.resolution_run_id).in_(older_run_ids),
        ],
        retired_entity_id=None,
        actor_id=run.created_by,
        note=f"superseded by exhausted resolution contract v{run.contract_version}",
    )


def entity_snapshot(entity: Entity | None) -> dict[str, Any]:
    if entity is None:
        return {}
    return {
        "id": str(entity.id),
        "project_id": str(entity.project_id),
        "tenant_id": str(entity.tenant_id) if entity.tenant_id else None,
        "entity_type": entity.entity_type,
        "canonical_name": entity.canonical_name,
        "aliases": list(entity.aliases or []),
        "properties": dict(entity.properties or {}),
        "mention_count": entity.mention_count,
        "source_documents": list(entity.source_documents or []),
        "context_summary": entity.context_summary,
        "archived_at": entity.archived_at.isoformat() if entity.archived_at else None,
    }


def relationship_rebase_summary(
    session: Session,
    *,
    retired_id: uuid.UUID,
) -> dict[str, int]:
    outgoing = session.exec(
        select(EntityRelationship).where(col(EntityRelationship.from_entity_id) == retired_id)
    ).all()
    incoming = session.exec(
        select(EntityRelationship).where(col(EntityRelationship.to_entity_id) == retired_id)
    ).all()
    return {
        "retired_outgoing_relationships": len(outgoing),
        "retired_incoming_relationships": len(incoming),
        "retired_endpoint_relationships": len(outgoing) + len(incoming),
    }


def profile_rebase_summary(
    session: Session,
    *,
    retired_id: uuid.UUID,
) -> dict[str, int]:
    property_rows = session.exec(
        select(OntologyPropertyProvenance).where(
            col(OntologyPropertyProvenance.entity_id) == retired_id
        )
    ).all()
    document_rows = session.exec(
        select(EntityDocumentContribution).where(
            col(EntityDocumentContribution.entity_id) == retired_id
        )
    ).all()
    source_rows = session.exec(
        select(OntologyEntityContribution).where(
            col(OntologyEntityContribution.canonical_entity_id) == retired_id
        )
    ).all()
    materialized_profiles = session.exec(
        select(EntityProfile).where(col(EntityProfile.entity_id) == retired_id)
    ).all()
    profile_rows = (
        len(property_rows) + len(document_rows) + len(source_rows) + len(materialized_profiles)
    )
    return {
        "property_provenance_rows": len(property_rows),
        "document_contribution_rows": len(document_rows),
        "source_contribution_rows": len(source_rows),
        "materialized_profile_rows": len(materialized_profiles),
        "profile_rows": profile_rows,
    }


def tenant_filter(stmt: Any, model: Any, tenant_id: uuid.UUID | None) -> Any:
    tenant_col = col(model.tenant_id)
    if tenant_id is None:
        return stmt.where(tenant_col.is_(None))
    return stmt.where(tenant_col == tenant_id)
