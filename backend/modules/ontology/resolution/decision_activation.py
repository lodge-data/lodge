"""Apply accepted merge decisions by activating an entity graph revision.

Accepting a decision records the human choice. The merge happens here: the
decisions compile into a revision and the revision is activated, which archives
each retired entity as a member of its keeper. Both run in the caller's
transaction, so a merge either fully applies or the whole request fails with
the reason. Nothing is half applied, and nothing is skipped silently.
"""

from __future__ import annotations

import uuid

from sqlalchemy import text
from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_resolution_decisions import (
    RESOLUTION_DECISION_ACCEPTED,
    EntityResolutionDecision,
)
from backend.models.knowledge.identity_resolution import EntityGraphRevision
from backend.modules.assets.types import AssetKind
from backend.modules.events.bus import build_domain_event, publish_and_persist
from backend.modules.ontology.entity_survivors import (
    foldable_members_of,
    merged_into,
    survivor_ids,
)
from backend.modules.ontology.fact_parity import (
    assert_fact_parity_since,
    snapshot_entity_facts,
)
from backend.modules.ontology.identity_resolution import (
    IdentityResolutionError,
    activate_entity_graph_revision,
    create_entity_graph_revision,
)
from backend.modules.ontology.resolution.decision_errors import (
    InvalidResolutionDecisionError,
)
from backend.modules.permissions.data_access.marking_lineage import copy_marking_sources


def apply_accepted_decisions(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    decision_ids: list[uuid.UUID],
    actor_id: uuid.UUID | None,
    label: str,
) -> EntityGraphRevision:
    """Compile and activate accepted decisions, or raise with the reason."""

    if not decision_ids:
        raise InvalidResolutionDecisionError("no accepted decisions to apply")
    try:
        revision = create_entity_graph_revision(
            session,
            tenant_id=tenant_id,
            project_id=project_id,
            source_kind="entity_resolution_decision",
            source_run_id=None,
            source_decision_id=decision_ids[-1],
            source_decision_ids=decision_ids,
            actor_id=actor_id,
            label=label,
        )
    except IdentityResolutionError as exc:
        raise InvalidResolutionDecisionError(
            f"entity graph revision could not be compiled: {exc}"
        ) from exc
    try:
        activate_entity_graph_revision(
            session,
            revision_id=revision.id,
            tenant_id=tenant_id,
            actor_id=actor_id,
        )
    except IdentityResolutionError as exc:
        raise InvalidResolutionDecisionError(f"the merge could not be applied: {exc}") from exc
    survivor_of = _require_applied(session, revision_id=revision.id, decision_ids=decision_ids)
    # Where each decision's survivor itself ended up once every merge applied.
    final = survivor_ids(session, project_id=project_id, entity_ids=set(survivor_of.values()))
    # The folds copy edits and markings onto survivors; they never remove one.
    parity_ids = {*survivor_of, *final.values()}
    facts_before = snapshot_entity_facts(session, parity_ids)
    _fold_profile_edits(session, project_id=project_id, survivor_of=survivor_of, final=final)
    _carry_marking_sources(session, project_id=project_id, survivor_of=survivor_of, final=final)
    assert_fact_parity_since(session, facts_before)
    _announce_retirements(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        actor_id=actor_id,
        survivor_of=survivor_of,
    )
    return revision


def _require_applied(
    session: Session, *, revision_id: uuid.UUID, decision_ids: list[uuid.UUID]
) -> dict[uuid.UUID, uuid.UUID]:
    """Each retired entity's survivor, or fail when activation held a decision back.

    Activation rejects a merge that would collapse a relationship into a
    self-loop. For a merge a person asked for, that is an error to report,
    not a review item to leave behind. The check reads the activated
    revision's membership, which is what hides a retired entity on Main and
    on a branch alike (a branch never archives the Main row it resolves).
    """

    session.flush()
    held_back: list[str] = []
    retired_ids: dict[uuid.UUID, uuid.UUID] = {}
    for decision_id in decision_ids:
        decision = session.get(EntityResolutionDecision, decision_id)
        if decision is None:
            raise InvalidResolutionDecisionError(f"resolution decision {decision_id} disappeared")
        session.refresh(decision)
        if decision.status != RESOLUTION_DECISION_ACCEPTED:
            reason = decision.decision_note or "no reason recorded"
            held_back.append(f"{decision.id} ({decision.status}: {reason})")
            continue
        if decision.retired_entity_id is not None:
            retired_ids[decision.id] = decision.retired_entity_id
    folded = merged_into(
        session, revision_id=revision_id, member_ids=list(set(retired_ids.values()))
    )
    held_back.extend(
        f"{decision_id} (the retired entity is still live)"
        for decision_id, retired_id in retired_ids.items()
        if retired_id not in folded
    )
    if held_back:
        raise InvalidResolutionDecisionError(
            "the merge was held back during activation: " + "; ".join(held_back)
        )
    return folded


def _fold_profile_edits(
    session: Session,
    *,
    project_id: uuid.UUID,
    survivor_of: dict[uuid.UUID, uuid.UUID],
    final: dict[uuid.UUID, uuid.UUID],
) -> None:
    """Carry the retired entities' human profile edits to their survivors.

    The fold runs in SQL (``lodge_fold_entity_profile_edits``) because the
    reviewer may not be able to read a member's profile at all: its inputs
    can carry protected values. The function applies the fold rule itself
    (a member with its own record requirement other than the survivor's keeps
    its edits), moves only the edit layers, and leaves the survivor's profile
    stale for the next reader allowed to rebuild it.
    """

    if not survivor_of:
        return
    members_by_survivor: dict[uuid.UUID, list[uuid.UUID]] = {}
    for retired_id, survivor_id in survivor_of.items():
        members_by_survivor.setdefault(final[survivor_id], []).append(retired_id)
    for survivor_id, members in sorted(members_by_survivor.items(), key=lambda item: str(item[0])):
        session.execute(
            text(
                "SELECT lodge_fold_entity_profile_edits("
                ":project, :survivor, CAST(:members AS uuid[]))"
            ),
            {"project": project_id, "survivor": survivor_id, "members": sorted(members, key=str)},
        )


def _carry_marking_sources(
    session: Session,
    *,
    project_id: uuid.UUID,
    survivor_of: dict[uuid.UUID, uuid.UUID],
    final: dict[uuid.UUID, uuid.UUID],
) -> None:
    """Give each survivor the protections of the members whose values it shows.

    A survivor shows its foldable members' values, so a marking that withholds
    a member from a surface (an agent, say) must withhold the survivor from it
    too, or the merge would hand those values to the very readers the marking
    excludes. The copy keeps the marking's origin and a link to its source, so
    removing the original decision is traceable. Members that cannot fold keep
    their facts, and their markings, to themselves.
    """

    if not survivor_of:
        return
    for survivor_id, members in foldable_members_of(
        session, canonical_ids=set(final.values())
    ).items():
        for member in members:
            if member in survivor_of:
                copy_marking_sources(
                    session,
                    project_id=project_id,
                    kind="entity",
                    source_id=member,
                    target_id=survivor_id,
                )


def _announce_retirements(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    actor_id: uuid.UUID | None,
    survivor_of: dict[uuid.UUID, uuid.UUID],
) -> None:
    """Tell event consumers that each retired entity left the live graph.

    A retired entity is archived behind its survivor, not deleted, and the
    archive happens in bulk SQL that emits nothing per row. The search indexer
    reindexes only assets named by an event (so the retired document would
    stay live in search) and the operational map streams object changes from
    the same events. ``asset.archive`` names each retired entity for both. The
    events join the caller's transaction, so a failed merge announces nothing.
    """

    for retired_id, survivor_id in sorted(survivor_of.items(), key=lambda item: str(item[0])):
        retired = session.get(Entity, retired_id)
        publish_and_persist(
            session,
            build_domain_event(
                tenant_id=tenant_id,
                actor_id=actor_id,
                verb="asset.archive",
                asset_kind=AssetKind.ENTITY.value,
                asset_id=retired_id,
                project_id=project_id,
                payload={
                    "survivor_id": str(survivor_id),
                    "entity_name": retired.canonical_name if retired is not None else None,
                    "reason": "dedup_merge",
                },
            ),
        )


__all__ = ["apply_accepted_decisions"]
