"""Stage orchestration for inferred relationship projection."""

from __future__ import annotations

import logging
import uuid

from sqlmodel import Session

from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.modules.ontology.entity_profiles.service import ensure_entity_profile
from backend.modules.ontology.graph_facts.service import accept_graph_fact_proposal
from backend.modules.ontology.inferred_relationships.adapter import (
    ActiveAgentRelationshipInferenceAdapter,
)
from backend.modules.ontology.inferred_relationships.candidates import (
    eligible_entities,
    enabled_relationship_types,
    existing_proposal_blocks_pair,
    existing_relationship_blocks_pair,
    optional_int,
    source_evidence_candidate_pairs,
)
from backend.modules.ontology.inferred_relationships.contracts import (
    InferredRelationshipProjectionSummary,
    RelationshipInferenceAdapter,
    RelationshipInferenceCandidate,
    RelationshipInferenceUnavailable,
)
from backend.modules.ontology.inferred_relationships.payloads import relationship_evidence
from backend.modules.ontology.inferred_relationships.proposals import (
    inferred_relationship_proposal_key,
    should_auto_accept,
    upsert_inferred_proposal,
)
from backend.modules.ontology.relationship_types import (
    normalize_relationship_inference_policy,
)

logger = logging.getLogger(__name__)


def run_inferred_relationship_projection_stage(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    projection_run: OntologyProjectionRun,
    actor_id: uuid.UUID | None,
    adapter: RelationshipInferenceAdapter | None = None,
    relationship_type_names: tuple[str, ...] = (),
) -> InferredRelationshipProjectionSummary:
    """Run enabled relationship-type inference policies for one project."""

    relationship_types = enabled_relationship_types(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        relationship_type_names=relationship_type_names,
    )
    if not relationship_types:
        return InferredRelationshipProjectionSummary(
            skipped_reason="no inferred relationship projectors configured"
        )
    if adapter is None:
        try:
            adapter = ActiveAgentRelationshipInferenceAdapter(session)
        except RelationshipInferenceUnavailable as exc:
            return InferredRelationshipProjectionSummary(
                enabled_relationship_types=len(relationship_types),
                skipped_reason=str(exc),
            )

    counts: dict[str, int] = {
        "candidate_pairs_considered": 0,
        "candidate_pairs_blocked": 0,
        "candidate_pairs_sent": 0,
        "model_calls": 0,
        "model_failures": 0,
        "proposals_created": 0,
        "proposals_refreshed": 0,
        "proposals_suppressed": 0,
        "auto_accepted": 0,
        "needs_review": 0,
        "below_threshold": 0,
    }
    error_samples: list[str] = []
    for relationship_type in relationship_types:
        policy = normalize_relationship_inference_policy(relationship_type.inference_policy)
        from_entities = eligible_entities(
            session,
            tenant_id=tenant_id,
            project_id=project_id,
            entity_type=relationship_type.from_entity_type,
            endpoint_limit=optional_int(policy.get("endpoint_limit")),
            filters=policy.get("from_entity_filters") or {},
        )
        to_entities = eligible_entities(
            session,
            tenant_id=tenant_id,
            project_id=project_id,
            entity_type=relationship_type.to_entity_type,
            endpoint_limit=optional_int(policy.get("endpoint_limit")),
            filters=policy.get("to_entity_filters") or {},
        )
        candidate_pairs = source_evidence_candidate_pairs(
            session,
            tenant_id=tenant_id,
            project_id=project_id,
            projection_run=projection_run,
            relationship_type=relationship_type,
            from_entities=from_entities,
            to_entities=to_entities,
        )
        candidate_limit = optional_int(policy.get("candidate_limit"))
        sent_for_type = 0
        for from_entity, to_entity in candidate_pairs:
            counts["candidate_pairs_considered"] += 1
            if candidate_limit is not None and sent_for_type >= candidate_limit:
                counts["candidate_pairs_blocked"] += 1
                continue
            if from_entity.id == to_entity.id or existing_relationship_blocks_pair(
                session,
                tenant_id=tenant_id,
                project_id=project_id,
                relationship_type=relationship_type.name,
                from_entity_id=from_entity.id,
                to_entity_id=to_entity.id,
            ):
                counts["candidate_pairs_blocked"] += 1
                continue
            proposal_key = inferred_relationship_proposal_key(
                relationship_type=relationship_type.name,
                from_entity_id=from_entity.id,
                to_entity_id=to_entity.id,
            )
            if existing_proposal_blocks_pair(
                session,
                tenant_id=tenant_id,
                project_id=project_id,
                proposal_key=proposal_key,
            ):
                counts["candidate_pairs_blocked"] += 1
                continue
            from_profile = ensure_entity_profile(
                session,
                from_entity,
                actor_id=actor_id,
                generate_llm_summary=False,
            )
            to_profile = ensure_entity_profile(
                session,
                to_entity,
                actor_id=actor_id,
                generate_llm_summary=False,
            )
            evidence_summary, evidence_locator = relationship_evidence(
                from_entity=from_entity,
                to_entity=to_entity,
                from_profile=from_profile,
                to_profile=to_profile,
                relationship_type=relationship_type,
                policy=policy,
            )
            candidate = RelationshipInferenceCandidate(
                relationship_type=relationship_type,
                policy=policy,
                from_entity=from_entity,
                to_entity=to_entity,
                from_profile=from_profile,
                to_profile=to_profile,
                evidence_summary=evidence_summary,
                evidence_locator=evidence_locator,
                proposal_key=proposal_key,
            )
            sent_for_type += 1
            counts["candidate_pairs_sent"] += 1
            counts["model_calls"] += 1
            try:
                inference = adapter.infer_relationship(candidate)
            except Exception as exc:  # noqa: BLE001 - adapter boundary is external
                counts["model_failures"] += 1
                if len(error_samples) < 5:
                    error_samples.append(f"{relationship_type.name}: {type(exc).__name__}")
                logger.warning(
                    "relationship inference failed for type=%s from=%s to=%s",
                    relationship_type.name,
                    from_entity.id,
                    to_entity.id,
                    exc_info=True,
                )
                continue
            if inference is None or not inference.relationship_exists:
                counts["below_threshold"] += 1
                continue
            if inference.confidence < float(policy["confidence_threshold"]):
                counts["below_threshold"] += 1
                continue
            upsert = upsert_inferred_proposal(
                session,
                tenant_id=tenant_id,
                project_id=project_id,
                relationship_type=relationship_type,
                policy=policy,
                projection_run=projection_run,
                actor_id=actor_id,
                candidate=candidate,
                inference=inference,
            )
            if upsert.suppressed:
                counts["proposals_suppressed"] += 1
                continue
            if upsert.created:
                counts["proposals_created"] += 1
            else:
                counts["proposals_refreshed"] += 1
            if should_auto_accept(policy, inference.confidence):
                accept_graph_fact_proposal(
                    session,
                    upsert.proposal.id,
                    tenant_id=tenant_id,
                    project_id=project_id,
                    actor_id=actor_id,
                    note="auto-accepted by inferred relationship policy",
                )
                counts["auto_accepted"] += 1
            else:
                counts["needs_review"] += 1
    return InferredRelationshipProjectionSummary(
        enabled_relationship_types=len(relationship_types),
        candidate_pairs_considered=counts["candidate_pairs_considered"],
        candidate_pairs_blocked=counts["candidate_pairs_blocked"],
        candidate_pairs_sent=counts["candidate_pairs_sent"],
        model_calls=counts["model_calls"],
        model_failures=counts["model_failures"],
        proposals_created=counts["proposals_created"],
        proposals_refreshed=counts["proposals_refreshed"],
        proposals_suppressed=counts["proposals_suppressed"],
        auto_accepted=counts["auto_accepted"],
        needs_review=counts["needs_review"],
        below_threshold=counts["below_threshold"],
        error_samples=tuple(error_samples),
    )


__all__ = ["run_inferred_relationship_projection_stage"]
