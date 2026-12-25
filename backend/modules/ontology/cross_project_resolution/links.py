"""Record a cross-project match as a link, and keep it out of the merge machinery.

A match between records of two projects is never a merge: a merge archives the
retired record into its keeper, which would write the other project's rows and
make one project's record a member of another's. The match becomes a
relationship of the source project, of the run's declared link type, from the
source record to the other project's record, written through the registry's
``create_relationship`` like the manual link route, so the endpoint stamps, the
cross-project read policy and inbound-link accounting all apply.

The decision ledger still records the pair, so a person's verdict outlives later
runs. A cross-project decision is never ``accepted``: accepted decisions are
replayed project-wide into merge revisions. A linked pair is recorded the way a
specialization is, as a protected non-merge (``rejected``) whose
``resolved_outcome`` is ``same_entity``. ``accept_decision`` and batch
adjudication refuse cross-project decisions (``decision_guard.refuse_merge``).
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlmodel import Session

from backend.core.ontology.registry.relationships import create_relationship
from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.entity_resolution_decisions import (
    AUTO_APPLIED_DISPOSITION,
    RESOLUTION_DECISION_PROPOSED,
    RESOLUTION_DECISION_REJECTED,
    EntityResolutionDecision,
)
from backend.models.knowledge.identity_resolution_constants import (
    CROSS_PROJECT_LINK_SOURCE_KIND,
)
from backend.modules.assets import AssetKind
from backend.modules.ontology.cross_project_resolution.access import LinkType
from backend.modules.ontology.graph_facts.projectors import (
    GRAPH_FACT_REVIEW_PROJECTOR_ID,
    GRAPH_FACT_REVIEW_STAGE_STATUSES,
)
from backend.modules.ontology.identity_resolution.outcomes import PairResolution
from backend.modules.ontology.projection.contract import (
    complete_projection_run,
    start_projection_run,
)
from backend.modules.ontology.resolution import helpers
from backend.modules.ontology.resolution.decision_proposals import resolution_pair_key
from backend.modules.permissions.data_access.grant_inputs import grant_input_writer

SAME_ENTITY_OUTCOME = "same_entity"
#: ``prediction_metadata`` keys naming where the match points.
TARGET_PROJECT_KEY = "target_project_id"
LINK_TYPE_KEY = "link_relationship_type"
#: The run's entity type in the source project, as the link type names it.
SOURCE_TYPE_KEY = "source_entity_type"
#: The blocking lanes that proposed the pair.
BLOCKING_LANES_KEY = "blocking_lanes"


def create_link(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    source_entity_id: uuid.UUID,
    target_entity_id: uuid.UUID,
    link: LinkType,
    actor_id: uuid.UUID | None,
    metadata: dict[str, Any],
) -> EntityRelationship:
    """Write the source project's link to the other project's record."""

    projection_run, envelope = start_projection_run(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        source_asset_kind=AssetKind.ENTITY,
        source_asset_id=source_entity_id,
        trigger_kind="entity_resolution_cross_project_link",
        projector_id=GRAPH_FACT_REVIEW_PROJECTOR_ID,
        write_scope=(
            f"{GRAPH_FACT_REVIEW_PROJECTOR_ID}:cross_project_link:"
            f"{source_entity_id}:{target_entity_id}:{link.name}"
        ),
        actor_id=actor_id,
        metadata={
            "from_entity_id": str(source_entity_id),
            "to_entity_id": str(target_entity_id),
            "relationship_type": link.name,
            **metadata,
        },
        stage_statuses=GRAPH_FACT_REVIEW_STAGE_STATUSES,
    )
    new_id = uuid.uuid4()
    with grant_input_writer(
        session,
        project_id,
        actor_id,
        kind="relationship",
        target_ids=(new_id,),
        linked_entity_ids=(source_entity_id, target_entity_id),
    ):
        relationship = create_relationship(
            session,
            project_id,
            source_entity_id,
            target_entity_id,
            link.name,
            projection_envelope=envelope,
            qualifier_discriminators=link.qualifier_discriminators,
            new_relationship_id=new_id,
        )
    complete_projection_run(
        session, projection_run, metadata={"relationship_id": str(relationship.id)}
    )
    return relationship


def record_pair_decision(
    session: Session,
    *,
    run_id: uuid.UUID,
    source: Entity,
    target: Entity,
    existing: EntityResolutionDecision | None,
    keyspace: str,
    evidence_value: str,
    resolution: PairResolution,
    metadata: dict[str, Any],
    linked: bool,
) -> EntityResolutionDecision:
    """Write or refresh the pair's decision: proposed for review, or an auto-applied link.

    ``existing`` is the pair's governing decision (``helpers.decisions_for_pairs``).
    The caller has skipped pairs a person already decided, so it is an open
    proposal or a closed unprotected one, and is refreshed.
    """

    label, value = "cross_project_name_match", evidence_value[:2048]
    decision = existing or EntityResolutionDecision(
        tenant_id=source.tenant_id,
        project_id=source.project_id,
        entity_type_name=keyspace,
        pair_key=resolution_pair_key(source.id, target.id),
        source_kind=CROSS_PROJECT_LINK_SOURCE_KIND,
        evidence_label=label,
        evidence_value=value,
    )
    decision.source_kind = CROSS_PROJECT_LINK_SOURCE_KIND
    decision.evidence_label = label
    decision.evidence_value = value
    decision.source_entity_id = source.id
    decision.candidate_entity_id = target.id
    decision.source_entity_snapshot = helpers.entity_snapshot(source)
    decision.candidate_entity_snapshot = helpers.entity_snapshot(target)
    decision.resolution_run_id = run_id
    decision.predicted_outcome = resolution.outcome
    decision.predicted_confidence = resolution.confidence
    reopen_for_review(decision, metadata=metadata)
    if linked:
        decision.status = RESOLUTION_DECISION_REJECTED
        decision.protected = True
        decision.decided_at = utcnow()
        decision.decision_note = f"Linked by resolution run {run_id}"
        decision.resolved_outcome = SAME_ENTITY_OUTCOME
        decision.resolution_disposition = AUTO_APPLIED_DISPOSITION
    session.add(decision)
    return decision


def reopen_for_review(decision: EntityResolutionDecision, *, metadata: dict[str, Any]) -> None:
    """Make ``decision`` an open, unprotected proposal carrying ``metadata``."""

    decision.prediction_metadata = metadata
    decision.status = RESOLUTION_DECISION_PROPOSED
    decision.protected = False
    decision.winner_entity_id = None
    decision.retired_entity_id = None
    decision.decided_by = None
    decision.decided_via = None
    decision.decided_at = None
    decision.decision_note = None
    decision.resolved_outcome = None
    decision.resolution_disposition = None


__all__ = [
    "BLOCKING_LANES_KEY",
    "LINK_TYPE_KEY",
    "SAME_ENTITY_OUTCOME",
    "SOURCE_TYPE_KEY",
    "TARGET_PROJECT_KEY",
    "create_link",
    "record_pair_decision",
    "reopen_for_review",
]
