"""Apply accepted entity-resolution decisions to graph revisions."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import bindparam, text
from sqlmodel import Session

from backend.core.ontology.branch_scope import current_project_branch_id
from backend.models.base import utcnow
from backend.models.knowledge.entity_resolution_decisions import (
    RESOLUTION_DECISION_ACCEPTED,
    human_decision_sql,
)
from backend.models.knowledge.identity_resolution import (
    RESOLUTION_CANDIDATE_AUTO_MERGE,
    EntityGraphRevision,
    EntityResolutionCandidate,
)
from backend.modules.ontology.identity_resolution.revisions.revision_components import (
    _chunks,
    _edge_entity_ids,
    _MemberEvidence,
    _membership_rows_for_components,
    _ResolutionEdge,
    _store_evidence,
    _UnionFind,
)
from backend.modules.ontology.identity_resolution.revisions.revision_decision_evidence import (
    evidence_decision_scope,
    stale_hard_identifier_decision_count,
)
from backend.modules.ontology.identity_resolution.revisions.revision_decision_parent_edges import (
    _effective_parent_membership_edges,
)
from backend.modules.ontology.identity_resolution.revisions.revision_decision_ranks import (
    _delete_component_memberships,
    _entity_canonical_ranks,
    _entity_relationship_requirements,
    fill_member_entity_snapshots,
)
from backend.modules.ontology.identity_resolution.revisions.revision_decisions_constants import (
    _COMPONENT_QUERY_CHUNK_SIZE,
)
from backend.modules.ontology.identity_resolution.revisions.revision_fast_pairs import (
    apply_decision_pair_memberships_if_possible,
    apply_disjoint_pair_memberships_if_possible,
)
from backend.modules.ontology.identity_resolution.revisions.revision_membership_writes import (
    bulk_upsert_memberships,
)
from backend.modules.ontology.identity_resolution.revisions.revision_sql import (
    effective_revision_membership_cte,
)
from backend.modules.ontology.identity_resolution.revisions.survivor_elections import (
    effective_elections,
    election_source_revision_id,
)
from backend.modules.ontology.identity_resolution.type_scope import entity_type_parent_map
from backend.modules.ontology.identity_resolution.types import IdentityResolutionError


def _apply_accepted_decision_memberships(
    session: Session,
    *,
    revision: EntityGraphRevision,
    source_run_id: uuid.UUID | None,
    source_run_ids: list[uuid.UUID] | None = None,
    source_decision_id: uuid.UUID | None,
    source_decision_ids: list[uuid.UUID] | None = None,
    accepted_candidates: list[EntityResolutionCandidate] | None = None,
    replay_revision_id: uuid.UUID | None = None,
    include_archived_rank_candidates: bool = False,
    evidence_decision_ids: list[uuid.UUID] | None = None,
) -> str:
    """Compile accepted decisions into ``revision``'s memberships.

    A revision with a parent inherits the parent's survivors. A parentless
    replay (an operator repair) keeps the survivors of the revision named in
    its metadata (see ``election_source_revision_id``).

    ``evidence_decision_ids`` narrows the stale hard-identifier check (see
    ``evidence_decision_scope``).
    """

    run_ids = _normalized_source_run_ids(source_run_id=source_run_id, source_run_ids=source_run_ids)
    decision_ids = _normalized_source_decision_ids(
        source_decision_id=source_decision_id,
        source_decision_ids=source_decision_ids,
    )
    if not run_ids and not decision_ids and accepted_candidates is None:
        return "none"
    evidence_decision_id, evidence_source_decision_ids = evidence_decision_scope(
        source_decision_id=source_decision_id,
        source_decision_ids=source_decision_ids,
        evidence_decision_ids=evidence_decision_ids,
    )
    stale_hard_identifier_decisions = stale_hard_identifier_decision_count(
        session,
        tenant_id=revision.tenant_id,
        project_id=revision.project_id,
        source_run_ids=run_ids,
        source_decision_id=evidence_decision_id,
        source_decision_ids=evidence_source_decision_ids,
    )
    if stale_hard_identifier_decisions:
        raise IdentityResolutionError(
            "entity graph revision cannot compile stale hard-identifier decisions"
        )
    # No missing-endpoint preflight (see create_entity_graph_revision):
    # dangling winners are impossible under the SET NULL FKs, and a deleted
    # retired row is what a legacy physical merge left behind.
    timestamp = utcnow()
    # The fast paths rank pairs by counts and know only the parent's
    # memberships, so a replay with its own election source takes the
    # component path, which keeps that source's survivors.
    election_source_id = election_source_revision_id(session, revision)
    separate_election_source = (
        revision.parent_revision_id is None and election_source_id is not None
    )
    if (
        not separate_election_source
        and source_decision_id is None
        and len(run_ids) <= 1
        and apply_disjoint_pair_memberships_if_possible(
            session,
            revision=revision,
            candidates=accepted_candidates,
            timestamp=timestamp,
        )
    ):
        return "candidate_disjoint_pairs"
    if (
        not separate_election_source
        and source_decision_id is None
        and accepted_candidates is None
        and apply_decision_pair_memberships_if_possible(
            session,
            revision=revision,
            source_run_ids=run_ids,
            timestamp=timestamp,
        )
    ):
        return "decision_disjoint_pairs"
    decision_edges = (
        _candidate_decision_edges(accepted_candidates)
        if accepted_candidates is not None
        else _accepted_decision_edges(
            session,
            revision=revision,
            source_run_ids=run_ids,
            source_decision_ids=decision_ids,
            replay_revision_id=replay_revision_id,
        )
    )
    if not decision_edges:
        return "none"

    parent_edges = _effective_parent_membership_edges(
        session,
        revision=revision,
        affected_entity_ids=_edge_entity_ids(decision_edges),
    )
    parent_canonical_ids = {edge.left_entity_id for edge in parent_edges}
    parent_canonical_by_member = {
        edge.right_entity_id: edge.left_entity_id for edge in parent_edges
    }
    edges = [*parent_edges, *decision_edges]
    union_find = _UnionFind()
    evidence_by_member: dict[uuid.UUID, _MemberEvidence] = {}
    for edge in edges:
        union_find.union(edge.left_entity_id, edge.right_entity_id)
        _store_evidence(
            evidence_by_member,
            member_entity_id=edge.right_entity_id,
            evidence=_MemberEvidence(
                rank=0 if edge.decision_id is not None else 2,
                decision_id=edge.decision_id,
                snapshot=edge.right_snapshot,
            ),
        )
        _store_evidence(
            evidence_by_member,
            member_entity_id=edge.left_entity_id,
            evidence=_MemberEvidence(
                rank=1 if edge.decision_id is not None else 2,
                decision_id=edge.decision_id,
                snapshot=edge.left_snapshot,
            ),
        )

    components = union_find.components()
    component_entity_ids = sorted(
        {entity_id for component in components.values() for entity_id in component},
        key=str,
    )
    visible_of = _branch_visible_replacements(session, entity_ids=component_entity_ids)
    component_id_set = set(component_entity_ids)
    excluded_entity_ids = {
        logical_id
        for logical_id, visible_id in visible_of.items()
        if visible_id in component_id_set
    }
    parent_canonical_ids = {
        visible_of.get(canonical_id, canonical_id) for canonical_id in parent_canonical_ids
    } - excluded_entity_ids
    parent_canonical_by_member = {
        member_id: visible_of.get(canonical_id, canonical_id)
        for member_id, canonical_id in parent_canonical_by_member.items()
    }
    if separate_election_source:
        # No parent edges exist for a parentless replay, so the source's
        # survivors are the only record of who already holds each cluster.
        parent_canonical_ids |= {
            visible_of.get(election.survivor_entity_id, election.survivor_entity_id)
            for election in effective_elections(
                session,
                revision_id=election_source_id,
                project_id=revision.project_id,
                survivor_ids=component_entity_ids,
            )
        } - excluded_entity_ids
    chosen_keeper_ids = {
        visible_of.get(edge.left_entity_id, edge.left_entity_id)
        for edge in decision_edges
        if edge.keeper_chosen
    } - excluded_entity_ids
    ranks_by_entity_id = _entity_canonical_ranks(
        session,
        revision=revision,
        entity_ids=component_entity_ids,
        include_archived=include_archived_rank_candidates,
    )
    relationship_requirements_by_entity_id = _entity_relationship_requirements(
        session,
        revision=revision,
        entity_ids=component_entity_ids,
    )
    membership_rows = _membership_rows_for_components(
        revision=revision,
        timestamp=timestamp,
        components=components.values(),
        ranks_by_entity_id=ranks_by_entity_id,
        evidence_by_member=evidence_by_member,
        relationship_requirements_by_entity_id=relationship_requirements_by_entity_id,
        parent_by_type=entity_type_parent_map(
            session,
            tenant_id=revision.tenant_id,
            project_id=revision.project_id,
        ),
        parent_canonical_ids=parent_canonical_ids,
        parent_canonical_by_member=parent_canonical_by_member,
        excluded_entity_ids=excluded_entity_ids,
        chosen_keeper_ids=chosen_keeper_ids,
    )
    _delete_component_memberships(
        session,
        revision=revision,
        member_entity_ids=component_entity_ids,
    )
    bulk_upsert_memberships(session, rows=membership_rows)
    fill_member_entity_snapshots(
        session,
        revision=revision,
        member_entity_ids=[
            row["member_entity_id"] for row in membership_rows if not row["entity_snapshot"]
        ],
        include_archived=include_archived_rank_candidates,
    )
    return "component_union"


def _branch_visible_replacements(
    session: Session,
    *,
    entity_ids: list[uuid.UUID],
) -> dict[uuid.UUID, uuid.UUID]:
    """Map hidden Main entity ids to the live branch copy in this scope."""

    branch_id = current_project_branch_id()
    if branch_id is None or not entity_ids:
        return {}
    replacements: dict[uuid.UUID, uuid.UUID] = {}
    stmt = text(
        """
        SELECT DISTINCT ON (change.logical_resource_id)
            change.logical_resource_id,
            change.resource_id
        FROM project_branch_changes change
        WHERE change.branch_id = :branch_id
          AND change.resource_kind = 'entity'
          AND change.change_type IN ('updated', 'created')
          AND (
              change.logical_resource_id IN :entity_ids
              OR change.resource_id IN :entity_ids
          )
        ORDER BY change.logical_resource_id, change.updated_at DESC, change.id DESC
        """
    ).bindparams(bindparam("entity_ids", expanding=True))
    for chunk in _chunks(entity_ids, _COMPONENT_QUERY_CHUNK_SIZE):
        for row in session.execute(
            stmt,
            {"branch_id": branch_id, "entity_ids": chunk},
        ):
            # A branch-created entity's change row maps the id to itself.
            # That is not a replacement, and recording it would exclude the
            # entity as "hidden by its branch copy" from canonical election.
            if row.logical_resource_id != row.resource_id:
                replacements[row.logical_resource_id] = row.resource_id
    return replacements


def _normalized_source_run_ids(
    *,
    source_run_id: uuid.UUID | None,
    source_run_ids: list[uuid.UUID] | None,
) -> list[uuid.UUID]:
    values = list(source_run_ids or [])
    if source_run_id is not None:
        values.append(source_run_id)
    return list(dict.fromkeys(values))


def _normalized_source_decision_ids(
    *,
    source_decision_id: uuid.UUID | None,
    source_decision_ids: list[uuid.UUID] | None,
) -> list[uuid.UUID]:
    values = list(source_decision_ids or [])
    if source_decision_id is not None:
        values.append(source_decision_id)
    return list(dict.fromkeys(values))


def _candidate_decision_edges(candidates: list[EntityResolutionCandidate]) -> list[_ResolutionEdge]:
    edges: list[_ResolutionEdge] = []
    seen_decision_ids: set[uuid.UUID] = set()
    for candidate in candidates:
        if (
            candidate.action != RESOLUTION_CANDIDATE_AUTO_MERGE
            or candidate.decision_id is None
            or candidate.source_entity_id is None
            or candidate.candidate_entity_id is None
            or candidate.decision_id in seen_decision_ids
        ):
            continue
        seen_decision_ids.add(candidate.decision_id)
        edges.append(
            _ResolutionEdge(
                decision_id=candidate.decision_id,
                left_entity_id=candidate.source_entity_id,
                right_entity_id=candidate.candidate_entity_id,
                left_snapshot={},
                right_snapshot={},
            )
        )
    return edges


def _accepted_decision_edges(
    session: Session,
    *,
    revision: EntityGraphRevision,
    source_run_ids: list[uuid.UUID],
    source_decision_ids: list[uuid.UUID],
    replay_revision_id: uuid.UUID | None,
) -> list[_ResolutionEdge]:
    rows: list[Any] = []
    params = {
        "tenant_id": revision.tenant_id,
        "project_id": revision.project_id,
        "accepted_status": RESOLUTION_DECISION_ACCEPTED,
    }
    if source_run_ids:
        rows.extend(
            session.execute(
                text(
                    f"""
                    SELECT
                        d.id AS decision_id,
                        COALESCE(d.winner_entity_id, d.source_entity_id) AS left_entity_id,
                        COALESCE(d.retired_entity_id, d.candidate_entity_id) AS right_entity_id,
                        (
                            d.winner_entity_id IS NOT NULL
                            AND {human_decision_sql("d")}
                        ) AS keeper_chosen
                    FROM entity_resolution_decisions d
                    WHERE d.resolution_run_id IN :source_run_ids
                      AND d.status = :accepted_status
                      AND d.project_id = :project_id
                      AND ((:tenant_id IS NULL AND d.tenant_id IS NULL)
                           OR d.tenant_id = :tenant_id)
                      AND COALESCE(d.winner_entity_id, d.source_entity_id) IS NOT NULL
                      AND COALESCE(d.retired_entity_id, d.candidate_entity_id) IS NOT NULL
                    """
                ).bindparams(bindparam("source_run_ids", expanding=True)),
                {**params, "source_run_ids": source_run_ids},
            ).all()
        )
    if source_decision_ids:
        if replay_revision_id is None:
            rows.extend(
                session.execute(
                    text(
                        """
                        SELECT
                            d.id AS decision_id,
                            COALESCE(d.winner_entity_id, d.source_entity_id) AS left_entity_id,
                            COALESCE(d.retired_entity_id, d.candidate_entity_id) AS right_entity_id,
                            d.winner_entity_id IS NOT NULL AS keeper_chosen
                        FROM entity_resolution_decisions d
                        WHERE d.id IN :source_decision_ids
                          AND d.status = :accepted_status
                          AND d.project_id = :project_id
                          AND ((:tenant_id IS NULL AND d.tenant_id IS NULL)
                               OR d.tenant_id = :tenant_id)
                          AND COALESCE(d.winner_entity_id, d.source_entity_id) IS NOT NULL
                          AND COALESCE(d.retired_entity_id, d.candidate_entity_id) IS NOT NULL
                        """
                    ).bindparams(bindparam("source_decision_ids", expanding=True)),
                    {**params, "source_decision_ids": source_decision_ids},
                ).all()
            )
        else:
            rows.extend(
                session.execute(
                    text(
                        f"""
                        WITH RECURSIVE
                        {
                            effective_revision_membership_cte(
                                revision_param="replay_revision_id",
                                include_self_overrides=False,
                            )
                        }
                        SELECT
                            membership.source_decision_id AS decision_id,
                            membership.canonical_entity_id AS left_entity_id,
                            membership.member_entity_id AS right_entity_id,
                            FALSE AS keeper_chosen
                        FROM effective_revision_memberships membership
                        WHERE membership.source_decision_id IN :source_decision_ids
                          AND membership.canonical_entity_id IS NOT NULL
                          AND membership.canonical_entity_id != membership.member_entity_id
                        """
                    ).bindparams(bindparam("source_decision_ids", expanding=True)),
                    {
                        "replay_revision_id": replay_revision_id,
                        "source_decision_ids": source_decision_ids,
                    },
                ).all()
            )
    edges: list[_ResolutionEdge] = []
    seen_edges: set[tuple[uuid.UUID, uuid.UUID, uuid.UUID]] = set()
    for row in rows:
        edge_key = (row.decision_id, row.left_entity_id, row.right_entity_id)
        if edge_key in seen_edges:
            continue
        seen_edges.add(edge_key)
        edges.append(
            _ResolutionEdge(
                decision_id=row.decision_id,
                left_entity_id=row.left_entity_id,
                right_entity_id=row.right_entity_id,
                left_snapshot={},
                right_snapshot={},
                keeper_chosen=bool(row.keeper_chosen),
            )
        )
    return edges
