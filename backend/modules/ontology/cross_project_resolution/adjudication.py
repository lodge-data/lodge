"""Read a cross-project run's pair records and adjudicate the pairs.

The source records come from the run's branch overlay and the target records
from their owner's Main. Pairs the contract's cannot-link rules settle are
decided here (``contract``); the rest go through the contract's cascade.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any

from sqlmodel import Session, col, select

from backend.core.ontology.owner_scope import owner_main_scope
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.identity_resolution import (
    EntityResolutionContract,
    EntityResolutionRun,
)
from backend.modules.ontology.identity_resolution.outcomes import (
    DISTINCT,
    INSUFFICIENT_CONTEXT,
    PairResolution,
)
from backend.modules.ontology.resolution.decision_proposals import resolution_pair_key

logger = logging.getLogger(__name__)

Pair = tuple[uuid.UUID, uuid.UUID]


def read_pair_entities(
    session: Session, *, run: EntityResolutionRun, target_project_id: uuid.UUID, pairs: dict
) -> dict[uuid.UUID, Entity]:
    """Read the source overlay and the foreign owner's published records."""

    by_id: dict[uuid.UUID, Entity] = {}
    for project_id, ids in (
        (run.project_id, {source for source, _target in pairs}),
        (target_project_id, {target for _source, target in pairs}),
    ):
        if not ids:
            continue
        with owner_main_scope(project_id, session):
            rows = session.exec(
                select(Entity).where(
                    col(Entity.id).in_(sorted(ids)), col(Entity.project_id) == project_id
                )
            ).all()
        by_id.update({row.id: row for row in rows})
    missing = {entity_id for pair in pairs for entity_id in pair} - set(by_id)
    if missing:
        raise ValueError(f"{len(missing)} blocked records disappeared during the run")
    return by_id


def adjudicate_pairs(
    session: Session,
    *,
    contract: EntityResolutionContract,
    entities: dict[uuid.UUID, Entity],
    pairs: dict[Pair, float],
    progress: Any,
    checkpoint_store: Any,
) -> tuple[dict[str, PairResolution], dict[str, str]]:
    if not pairs:
        return {}, {}
    from backend.modules.ontology.identity_resolution.candidates.candidates import (
        _adjudicate_pairs,
    )
    from backend.modules.ontology.identity_resolution.candidates.property_conflicts import (
        conflicting_property_paths,
        unverified_property_paths,
    )

    rules = list(contract.cannot_link_rules or [])
    guarded: dict[str, PairResolution] = {}
    scoreable = set()
    scoring_entities = {}
    for left, right in pairs:
        key = resolution_pair_key(left, right)
        properties = (entities[left].properties or {}, entities[right].properties or {})
        if rules and conflicting_property_paths(*properties, rules=rules):
            guarded[key] = PairResolution(
                DISTINCT, 1.0, "The records disagree on a required property."
            )
        elif rules and unverified_property_paths(properties, rules=rules):
            guarded[key] = PairResolution(
                INSUFFICIENT_CONTEXT, 0.0, "A required property could not be verified."
            )
        else:
            scoreable.add(key)
            scoring_entities[left] = entities[left]
            scoring_entities[right] = entities[right]
    guarded_backends = dict.fromkeys(guarded, "contract")
    if not scoreable:
        return guarded, guarded_backends
    outcomes, backends, error = _adjudicate_pairs(
        session,
        contract=contract,
        entities=list(scoring_entities.values()),
        scoreable_keys=scoreable,
        progress=progress,
        checkpoint_store=checkpoint_store,
    )
    if error:
        logger.warning("cross-project adjudication reported an error: %s", error)
    return {**outcomes, **guarded}, {**backends, **guarded_backends}


__all__ = ["adjudicate_pairs", "read_pair_entities"]
