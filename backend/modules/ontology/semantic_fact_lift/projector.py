"""Source-defined semantic relationship lifts from fact entities."""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Mapping
from time import perf_counter
from typing import Any

from sqlmodel import Session

import backend.modules.ontology.read_models.maintenance as rel_storage
from backend.models.knowledge.entities import Entity
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.ontology.operations.object_state import ensure_branch_relationship
from backend.modules.ontology.projection.contract import ProjectionEnvelope
from backend.modules.ontology.projection_registry.deterministic_relationships import (
    SEMANTIC_FACT_LIFT_PROJECTOR_KEY,
    stable_relationship_contribution_key,
)
from backend.modules.ontology.relationship_contributions.service import (
    create_relationship_contribution_active_key_table,
    delete_stale_relationship_contributions_using_active_key_table,
    drop_relationship_contribution_active_key_table,
    relationship_contribution_ids_by_key,
    stage_relationship_contribution_active_keys,
    upsert_relationship_contribution,
)
from backend.modules.ontology.semantic_fact_lift.contracts import (
    SemanticFactLiftRelationshipSpec,
    SemanticFactLiftSpec,
)
from backend.modules.ontology.semantic_fact_lift.edge_projection import (
    apply_existing_semantic_edge_projection,
)
from backend.modules.ontology.semantic_fact_lift.edge_properties import (
    semantic_fact_lift_edge_properties,
)
from backend.modules.ontology.semantic_fact_lift.payloads import (
    semantic_fact_lift_evidence_locator,
    semantic_fact_lift_evidence_summary,
)
from backend.modules.ontology.semantic_fact_lift.persistence import (
    persist_semantic_fact_lift_outputs,
)
from backend.modules.ontology.semantic_fact_lift.store import (
    CHUNK_SIZE,
    RoleEndpoint,
    cleanup_removed_mapping_scopes,
    envelope_for_spec,
    load_endpoint_tenant_ids,
    load_fact_entities,
    load_role_endpoints,
    preload_existing_relationship_cache_for_candidates,
    relationship_types_with_existing_edges,
    unique_chunks,
)
from backend.modules.ontology.semantic_fact_lift.summary import (
    LiftCandidate,
    SemanticFactLiftProjectionSummary,
    add_stage_timing,
)
from backend.modules.ontology.tabular_mapping.common import MappingValidationError, _json_safe
from backend.modules.ontology.tabular_mapping.materialization.relationship_buffers import (
    PendingTabularRelationship,
    TabularRelationshipRef,
    append_relationship_contribution_insert_value,
    append_relationship_insert_value,
    pending_tabular_relationship,
)


def project_semantic_fact_lifts(
    session: Session,
    *,
    mapping: TabularOntologyMapping,
    tenant_id: uuid.UUID | None,
    relationship_projection_envelope: ProjectionEnvelope,
    fact_entity_ids: Iterable[uuid.UUID],
    specs: Iterable[SemanticFactLiftSpec],
    predecessor_mapping_ids: Iterable[uuid.UUID] = (),
    maintain_read_model: bool = True,
) -> SemanticFactLiftProjectionSummary:
    """Project semantic entity-to-entity relationships from fact-row endpoints."""

    summary = SemanticFactLiftProjectionSummary()
    active_scope_pairs: set[tuple[str, str]] = set()
    specs = tuple(specs)
    fact_id_chunks = unique_chunks(fact_entity_ids, CHUNK_SIZE) if specs else []
    for spec in specs:
        envelope = envelope_for_spec(relationship_projection_envelope, mapping.id, spec.key)
        active_scope_pairs.add((envelope.projector_id, envelope.write_scope))
        _project_one_spec(
            session,
            mapping=mapping,
            tenant_id=tenant_id,
            envelope=envelope,
            fact_id_chunks=fact_id_chunks,
            spec=spec,
            summary=summary,
        )
    _add_cleanup_result(
        summary,
        cleanup_removed_mapping_scopes(
            session,
            tenant_id=tenant_id,
            project_id=mapping.project_id,
            mapping_id=mapping.id,
            active_scope_pairs=active_scope_pairs,
        ),
    )
    for predecessor_mapping_id in predecessor_mapping_ids:
        _add_cleanup_result(
            summary,
            cleanup_removed_mapping_scopes(
                session,
                tenant_id=tenant_id,
                project_id=mapping.project_id,
                mapping_id=predecessor_mapping_id,
                active_scope_pairs=set(),
            ),
        )
    if maintain_read_model:
        stage_started = perf_counter()
        if rel_storage.maintain_semantic_lift_read_model(session, summary=summary):
            add_stage_timing(summary, "relationship_read_model_maintenance", stage_started)
    return summary


def _add_cleanup_result(
    summary: SemanticFactLiftProjectionSummary,
    result: tuple[int, int, int],
) -> None:
    cleaned, deleted_contributions, deleted_edges = result
    summary.scopes_cleaned += cleaned
    summary.stale_relationship_contribution_count += deleted_contributions
    summary.stale_relationship_edge_count += deleted_edges


def _project_one_spec(
    session: Session,
    *,
    mapping: TabularOntologyMapping,
    tenant_id: uuid.UUID | None,
    envelope: ProjectionEnvelope,
    fact_id_chunks: list[list[uuid.UUID]],
    spec: SemanticFactLiftSpec,
    summary: SemanticFactLiftProjectionSummary,
) -> None:
    active_key_table = create_relationship_contribution_active_key_table(session)
    pending_contribution_updates: list[dict[str, Any]] = []
    pending_relationship_values: list[dict[str, Any]] = []
    pending_contribution_values: list[dict[str, Any]] = []
    run_relationship_cache: dict[tuple[uuid.UUID, uuid.UUID, str], TabularRelationshipRef] = {}
    stage_started = perf_counter()
    relationship_types_with_edges = relationship_types_with_existing_edges(
        session,
        tenant_id=tenant_id,
        project_id=mapping.project_id,
        relationship_types={relationship.relationship_type for relationship in spec.relationships},
    )
    add_stage_timing(summary, "relationship_type_existence_check", stage_started)
    try:
        for fact_chunk in fact_id_chunks:
            summary.chunks += 1
            stage_started = perf_counter()
            fact_entities = load_fact_entities(
                session,
                tenant_id=tenant_id,
                project_id=mapping.project_id,
                fact_entity_ids=set(fact_chunk),
                fact_entity_type=spec.fact_entity_type,
            )
            add_stage_timing(summary, "load_fact_entities", stage_started)
            if not fact_entities:
                continue
            loaded_fact_ids = list(fact_entities)
            stage_started = perf_counter()
            role_endpoints = load_role_endpoints(
                session,
                tenant_id=tenant_id,
                project_id=mapping.project_id,
                fact_ids=loaded_fact_ids,
                spec=spec,
            )
            add_stage_timing(summary, "load_role_endpoints", stage_started)
            stage_started = perf_counter()
            candidates = _build_candidates(
                fact_entities=fact_entities,
                fact_ids=loaded_fact_ids,
                role_endpoints=role_endpoints,
                spec=spec,
                mapping_id=mapping.id,
                summary=summary,
            )
            summary.candidates += len(candidates)
            add_stage_timing(summary, "build_candidates", stage_started)
            stage_started = perf_counter()
            existing_ids = relationship_contribution_ids_by_key(
                session,
                tenant_id=tenant_id,
                project_id=mapping.project_id,
                projection_envelope=envelope,
                contribution_keys=(candidate.contribution_key for candidate in candidates),
            )
            add_stage_timing(summary, "load_existing_contributions", stage_started)
            endpoint_ids = {
                entity_id
                for candidate in candidates
                for entity_id in (candidate.from_entity_id, candidate.to_entity_id)
            }
            stage_started = perf_counter()
            endpoint_tenant_ids = load_endpoint_tenant_ids(
                session,
                tenant_id=tenant_id,
                project_id=mapping.project_id,
                endpoint_ids=endpoint_ids,
            )
            add_stage_timing(summary, "load_endpoint_tenant_ids", stage_started)
            stage_started = perf_counter()
            relationship_cache = preload_existing_relationship_cache_for_candidates(
                session,
                tenant_id=tenant_id,
                project_id=mapping.project_id,
                candidates=candidates,
                relationship_types_with_edges=relationship_types_with_edges,
                run_relationship_cache=run_relationship_cache,
            )
            add_stage_timing(summary, "preload_relationship_cache", stage_started)
            active_keys: list[str] = []
            stage_started = perf_counter()
            for candidate in candidates:
                locator = candidate.evidence_locator
                relationship_key = (
                    candidate.from_entity_id,
                    candidate.to_entity_id,
                    candidate.relationship_type,
                )
                endpoint_found, relationship_tenant_id = _relationship_tenant_id(
                    from_entity_id=candidate.from_entity_id,
                    to_entity_id=candidate.to_entity_id,
                    endpoint_tenant_ids=endpoint_tenant_ids,
                    projection_tenant_id=envelope.tenant_id,
                )
                if not endpoint_found:
                    summary.skipped_missing_endpoint += 1
                    continue
                edge = run_relationship_cache.get(relationship_key) or relationship_cache.get(
                    relationship_key
                )
                if edge is None:
                    edge = pending_tabular_relationship(
                        project_id=mapping.project_id,
                        tenant_id=relationship_tenant_id,
                        from_entity_id=candidate.from_entity_id,
                        to_entity_id=candidate.to_entity_id,
                        relationship_type=candidate.relationship_type,
                        properties=candidate.edge_properties,
                        projection_envelope=envelope,
                        source_locator=locator,
                        source_locator_validated=True,
                    )
                    append_relationship_insert_value(pending_relationship_values, edge)
                    summary.created_relationships += 1
                    run_relationship_cache[relationship_key] = edge
                if isinstance(edge, PendingTabularRelationship):
                    append_relationship_contribution_insert_value(
                        pending_values=pending_contribution_values,
                        project_id=mapping.project_id,
                        relationship=edge,
                        contribution_key=candidate.contribution_key,
                        relationship_type=candidate.relationship_type,
                        from_entity_id=candidate.from_entity_id,
                        to_entity_id=candidate.to_entity_id,
                        relationship_properties=candidate.relationship_properties,
                        source_locator=locator,
                        source_locator_validated=True,
                        evidence_locator=locator,
                        evidence_locator_validated=True,
                        evidence_summary=candidate.evidence_summary,
                        projection_envelope=envelope,
                        existing_contribution_ids_by_key=existing_ids,
                    )
                else:
                    # The preload probe carries no branch predicate, so inside
                    # a checked-out branch the cache is seeded with Main's
                    # edges. Seat the branch copy back in the run cache so
                    # later candidates for the same key keep writing to it
                    # rather than resurrecting the inherited row.
                    edge = ensure_branch_relationship(session, edge)
                    run_relationship_cache[relationship_key] = edge
                    merged_properties = {**(edge.properties or {}), **candidate.edge_properties}
                    changed_existing_edge = edge.properties != merged_properties
                    if changed_existing_edge:
                        edge.properties = merged_properties
                    changed_existing_edge = (
                        apply_existing_semantic_edge_projection(
                            edge,
                            envelope=envelope,
                            source_locator=locator,
                            source_locator_validated=True,
                        )
                        or changed_existing_edge
                    )
                    if changed_existing_edge:
                        session.add(edge)
                        summary.updated_relationships += 1
                    upsert_relationship_contribution(
                        session,
                        project_id=mapping.project_id,
                        relationship=edge,
                        contribution_key=candidate.contribution_key,
                        relationship_type=candidate.relationship_type,
                        from_entity_id=candidate.from_entity_id,
                        to_entity_id=candidate.to_entity_id,
                        relationship_properties=candidate.relationship_properties,
                        source_locator=locator,
                        source_locator_validated=True,
                        evidence_locator=locator,
                        evidence_locator_validated=True,
                        evidence_summary=candidate.evidence_summary,
                        projection_envelope=envelope,
                        existing_contribution_ids_by_key=existing_ids,
                        pending_existing_updates=pending_contribution_updates,
                        skip_existing_lookup=True,
                        flush=False,
                    )
                active_keys.append(candidate.contribution_key)
                summary.relationships += 1
            summary.active_keys += len(active_keys)
            summary.inserted_contributions += len(pending_contribution_values)
            summary.updated_contributions += len(pending_contribution_updates)
            add_stage_timing(summary, "apply_candidates", stage_started)
            persist_semantic_fact_lift_outputs(
                session,
                pending_relationship_values=pending_relationship_values,
                pending_contribution_values=pending_contribution_values,
                pending_contribution_updates=pending_contribution_updates,
                summary=summary,
            )
            stage_started = perf_counter()
            stage_relationship_contribution_active_keys(
                session,
                table_name=active_key_table,
                contribution_keys=active_keys,
            )
            add_stage_timing(summary, "stage_active_keys", stage_started)
        stage_started = perf_counter()
        stale_contributions, stale_edges = (
            delete_stale_relationship_contributions_using_active_key_table(
                session,
                tenant_id=tenant_id,
                project_id=mapping.project_id,
                projector_id=envelope.projector_id,
                write_scope=envelope.write_scope,
                active_key_table_name=active_key_table,
            )
        )
        add_stage_timing(summary, "delete_stale_outputs", stage_started)
    finally:
        drop_relationship_contribution_active_key_table(session, table_name=active_key_table)
    summary.stale_relationship_contribution_count += stale_contributions
    summary.stale_relationship_edge_count += stale_edges


def _build_candidates(
    *,
    fact_entities: Mapping[uuid.UUID, Entity],
    fact_ids: list[uuid.UUID],
    role_endpoints: Mapping[str, Mapping[uuid.UUID, list[RoleEndpoint]]],
    spec: SemanticFactLiftSpec,
    mapping_id: uuid.UUID,
    summary: SemanticFactLiftProjectionSummary,
) -> list[LiftCandidate]:
    candidates: list[LiftCandidate] = []
    for fact_id in fact_ids:
        fact = fact_entities[fact_id]
        for relationship in spec.relationships:
            from_endpoints = role_endpoints.get(relationship.from_role, {}).get(fact_id) or []
            to_endpoints = role_endpoints.get(relationship.to_role, {}).get(fact_id) or []
            if not from_endpoints or not to_endpoints:
                summary.skipped_missing_role += 1
                continue
            for from_endpoint in from_endpoints:
                for to_endpoint in to_endpoints:
                    if (
                        from_endpoint.entity_id == to_endpoint.entity_id
                        and not relationship.allow_self_relationship
                    ):
                        summary.skipped_self_relationship += 1
                        continue
                    properties = _relationship_properties(
                        mapping_id=mapping_id,
                        fact=fact,
                        spec=spec,
                        relationship=relationship,
                        from_endpoint=from_endpoint,
                        to_endpoint=to_endpoint,
                    )
                    contribution_key = stable_relationship_contribution_key(
                        projector_key=SEMANTIC_FACT_LIFT_PROJECTOR_KEY,
                        source_scope={
                            "mapping_id": str(mapping_id),
                            "lift_key": spec.key,
                            "fact_entity_id": str(fact_id),
                            "from_role": relationship.from_role,
                            "from_role_relationship_id": str(from_endpoint.relationship_id),
                            "to_role": relationship.to_role,
                            "to_role_relationship_id": str(to_endpoint.relationship_id),
                        },
                        relationship_type=relationship.relationship_type,
                        from_entity_id=from_endpoint.entity_id,
                        to_entity_id=to_endpoint.entity_id,
                    )
                    evidence_locator = semantic_fact_lift_evidence_locator(fact)
                    candidates.append(
                        LiftCandidate(
                            fact_id=fact_id,
                            from_entity_id=from_endpoint.entity_id,
                            to_entity_id=to_endpoint.entity_id,
                            relationship_type=relationship.relationship_type,
                            edge_properties=semantic_fact_lift_edge_properties(
                                mapping_id=mapping_id,
                                spec=spec,
                                relationship=relationship,
                            ),
                            relationship_properties={
                                **properties,
                                "_semantic_fact_lift": {
                                    **properties["_semantic_fact_lift"],
                                    "relationship_key": contribution_key,
                                },
                            },
                            contribution_key=contribution_key,
                            evidence_locator=evidence_locator,
                            evidence_summary=semantic_fact_lift_evidence_summary(
                                fact,
                                evidence_locator=evidence_locator,
                            ),
                        )
                    )
    return candidates


def _relationship_tenant_id(
    *,
    from_entity_id: uuid.UUID,
    to_entity_id: uuid.UUID,
    endpoint_tenant_ids: Mapping[uuid.UUID, uuid.UUID | None],
    projection_tenant_id: uuid.UUID | None,
) -> tuple[bool, uuid.UUID | None]:
    if from_entity_id not in endpoint_tenant_ids or to_entity_id not in endpoint_tenant_ids:
        return False, None
    endpoint_tenants = {
        tenant_id
        for tenant_id in (
            endpoint_tenant_ids[from_entity_id],
            endpoint_tenant_ids[to_entity_id],
        )
        if tenant_id is not None
    }
    if len(endpoint_tenants) > 1:
        raise MappingValidationError("relationship endpoints belong to different tenants")
    endpoint_tenant_id = next(iter(endpoint_tenants), None)
    if endpoint_tenant_id is not None and projection_tenant_id != endpoint_tenant_id:
        raise MappingValidationError(
            "projection envelope tenant_id does not match relationship endpoint tenant_id"
        )
    return True, endpoint_tenant_id or projection_tenant_id


def _relationship_properties(
    *,
    mapping_id: uuid.UUID,
    fact: Entity,
    spec: SemanticFactLiftSpec,
    relationship: SemanticFactLiftRelationshipSpec,
    from_endpoint: RoleEndpoint,
    to_endpoint: RoleEndpoint,
) -> dict[str, Any]:
    fact_properties = fact.properties or {}
    copied_properties = {
        item.property: _json_safe(fact_properties.get(item.source_property))
        for item in spec.fact_property_mappings
        if fact_properties.get(item.source_property) not in (None, "")
    }
    return {
        **relationship.properties,
        **copied_properties,
        "_semantic_fact_lift": {
            "mapping_id": str(mapping_id),
            "lift_key": spec.key,
            "fact_entity_id": str(fact.id),
            "projector_key": SEMANTIC_FACT_LIFT_PROJECTOR_KEY,
            "from_role": relationship.from_role,
            "from_role_relationship_id": str(from_endpoint.relationship_id),
            "to_role": relationship.to_role,
            "to_role_relationship_id": str(to_endpoint.relationship_id),
        },
    }
