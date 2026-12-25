"""Direct compiler for new row-bundled relationship observations."""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from typing import Any

from backend.models.knowledge.entities import Entity
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.ontology.projection.contract import ProjectionEnvelope
from backend.modules.ontology.tabular_mapping.common import (
    MappingValidation,
    MappingValidationError,
    _EntityEndpointRef,
)
from backend.modules.ontology.tabular_mapping.materialization.existing_relationships import (
    ExistingRelationshipCache,
)
from backend.modules.ontology.tabular_mapping.materialization.latest_relationship_rows import (
    EMPTY_SELECTION,
    LatestRowSelection,
)
from backend.modules.ontology.tabular_mapping.materialization.relationship_buffers import (
    TabularRelationshipRef,
)
from backend.modules.ontology.tabular_mapping.materialization.relationship_bundles import (
    append_relationship_bundle_observation,
    bundled_relationship_evidence_identity,
    merge_observation_intervals,
    new_relationship_bundle_value,
    set_relationship_bundle_interval,
    stable_bundled_relationship_id,
)
from backend.modules.ontology.tabular_mapping.materialization.relationship_targets import (
    relationship_source_value_sets,
)
from backend.modules.ontology.tabular_mapping.materialization.state import MaterializedRows
from backend.modules.ontology.tabular_mapping.materialization.target_identity_types import (
    coerce_target_identity,
)
from backend.modules.ontology.tabular_mapping.materialization.targets import (
    _ResolvedRelationshipMapping,
)
from backend.modules.ontology.tabular_mapping.valid_time import relationship_edge_interval


def can_compile_new_relationship_bundle(
    *,
    entity: Entity | _EntityEndpointRef,
    target: Entity | _EntityEndpointRef,
    relationship_type: str,
    entity_created: bool,
    relationship_cache: dict[tuple[uuid.UUID, uuid.UUID, str], TabularRelationshipRef],
) -> bool:
    """Return whether no physical edge can require merge/update semantics."""

    cache_key = (entity.id, target.id, relationship_type)
    return entity_created or (
        isinstance(relationship_cache, ExistingRelationshipCache)
        and relationship_cache.known_absent(cache_key)
    )


def compile_new_relationship_bundle_observation(
    *,
    rel: dict[str, Any],
    target: Entity | _EntityEndpointRef,
    row_key: str,
    mapping_id: uuid.UUID,
    project_id: uuid.UUID,
    entity: Entity | _EntityEndpointRef,
    source_projection_run_id: uuid.UUID,
    relationship_projection_envelope: ProjectionEnvelope,
    valid_from: Any,
    valid_to: Any,
    mapping_ordinal: int,
    result: MaterializedRows,
    merge_repeats: bool = False,
) -> None:
    """Compile one new edge directly into its source-row bundle.

    Eligibility proves the physical edge is absent. This deliberately skips
    locator, ORM edge, and generic contribution construction: the matching
    entity contribution is the single source-row ledger used by the logical
    edge and evidence views.
    """

    relationship_type = str(rel["relationship_type"])
    relationship_id = stable_bundled_relationship_id(
        tenant_id=relationship_projection_envelope.tenant_id,
        project_id=project_id,
        project_branch_id=relationship_projection_envelope.project_branch_id,
        from_entity_id=entity.id,
        to_entity_id=target.id,
        relationship_type=relationship_type,
    )
    evidence_id, relationship_key = bundled_relationship_evidence_identity(
        relationship_id=relationship_id,
        mapping_id=mapping_id,
        row_key=row_key,
        source_columns=rel["source_columns"],
    )
    result.observe_relationship_key(relationship_key, evidence_id)
    result.observe_relationship_id(relationship_id)
    result.pending_relationship_ids.add(relationship_id)

    bundle_key = (mapping_id, row_key)
    bundle = result.relationship_bundles_by_row_key.get(bundle_key)
    if bundle is None:
        bundle = new_relationship_bundle_value(
            tenant_id=relationship_projection_envelope.tenant_id,
            project_id=project_id,
            project_branch_id=relationship_projection_envelope.project_branch_id,
            mapping_id=mapping_id,
            projection_run_id=source_projection_run_id,
            relationship_projection_run_id=relationship_projection_envelope.run_id,
            source_entity_id=entity.id,
            row_key=row_key,
        )
        result.relationship_bundles_by_row_key[bundle_key] = bundle
        result.pending_tabular_relationship_bundle_values.append(bundle)
    if merge_repeats:
        # Every source row of the entity observes its edges again: merge this
        # batch's repeats here, and let the bundle upsert merge the batch
        # against the stored row, so no per-run memory grows with the rows.
        observation_key = (mapping_id, row_key, relationship_id)
        interval = merge_observation_intervals(
            result.relationship_observation_intervals.get(observation_key, (None, None)),
            (valid_from, valid_to),
        )
        result.relationship_observation_intervals[observation_key] = interval
        valid_from, valid_to = interval
        index = result.relationship_bundle_observation_index.get(observation_key)
        if index is not None:
            set_relationship_bundle_interval(bundle, index=index, interval=interval)
            return
        result.relationship_bundle_observation_index[observation_key] = len(
            bundle["relationship_ids"]
        )
    append_relationship_bundle_observation(
        bundle,
        relationship_id=relationship_id,
        target_entity_id=target.id,
        evidence_id=evidence_id,
        mapping_ordinal=mapping_ordinal,
        valid_from=valid_from,
        valid_to=valid_to,
    )


def compile_bundled_relationship_edges(
    *,
    row: Mapping[str, Any],
    source_row: dict[str, Any],
    row_key: str,
    row_index: int,
    entity: Entity | _EntityEndpointRef,
    mapping: TabularOntologyMapping,
    validation: MappingValidation,
    projection_envelope: ProjectionEnvelope,
    relationship_projection_envelope: ProjectionEnvelope,
    resolved_relationship_mappings: list[_ResolvedRelationshipMapping],
    result: MaterializedRows,
    latest_rows: LatestRowSelection = EMPTY_SELECTION,
) -> None:
    """Compile every direct-target edge of one source row into its bundle.

    Eligibility has already proven every target mapping is indexed by
    identity, so a row resolves its targets with dict lookups only.
    """

    scope_validated = False
    for mapping_ordinal, resolved in enumerate(resolved_relationship_mappings):
        if not latest_rows.keeps(mapping_ordinal, row_index):
            continue
        rel = resolved.relationship
        # A fanned column names several targets from this one row; a scalar
        # one names a single value set, so both walk the same loop.
        for values in relationship_source_value_sets(rel, row=row, row_index=row_index):
            # Coerce typed values before JSON evidence serialization can turn a
            # decimal into text and erase its numeric type.
            identity = coerce_target_identity(
                dict(zip(rel["target_identity_columns"], values)),
                resolved.target_identity_types,
            )
            if identity is None:
                continue
            target_values = tuple(identity.values())
            if any(value in (None, "") for value in target_values):
                continue
            target = resolved.direct_target_entities_by_identity.get(target_values)  # type: ignore[union-attr]
            if target is None:
                result.unresolved_targets.record(
                    row_key=row_key,
                    relationship_type=str(rel["relationship_type"]),
                    target_identity=identity,
                )
                continue
            if not scope_validated:
                validate_bundled_relationship_endpoints(
                    project_id=mapping.project_id,
                    entity=entity,
                    target=target,
                    projection_envelope=relationship_projection_envelope,
                )
                scope_validated = True
            # A time-series row is one dated observation; repeats widen the
            # edge through the bundle observation merge.
            valid_from, valid_to = relationship_edge_interval(rel, validation, source_row)
            compile_new_relationship_bundle_observation(
                rel=rel,
                target=target,
                row_key=row_key,
                mapping_id=mapping.id,
                project_id=mapping.project_id,
                entity=entity,
                source_projection_run_id=projection_envelope.run_id,
                relationship_projection_envelope=relationship_projection_envelope,
                valid_from=valid_from,
                valid_to=valid_to,
                mapping_ordinal=mapping_ordinal,
                result=result,
                merge_repeats=validation.relationships_from_every_source_row,
            )


def validate_bundled_relationship_endpoints(
    *,
    project_id: uuid.UUID,
    entity: Entity | _EntityEndpointRef,
    target: Entity | _EntityEndpointRef,
    projection_envelope: ProjectionEnvelope,
) -> None:
    if entity.project_id != project_id or target.project_id != project_id:
        raise MappingValidationError(
            "relationship endpoint does not belong to ontology write project_id"
        )
    endpoint_tenants = {
        tenant_id for tenant_id in (entity.tenant_id, target.tenant_id) if tenant_id is not None
    }
    if len(endpoint_tenants) > 1:
        raise MappingValidationError("relationship endpoints belong to different tenants")
    endpoint_tenant = next(iter(endpoint_tenants), None)
    if endpoint_tenant is not None and endpoint_tenant != projection_envelope.tenant_id:
        raise MappingValidationError(
            "projection envelope tenant_id does not match relationship endpoint tenant_id"
        )


__all__ = [
    "can_compile_new_relationship_bundle",
    "compile_new_relationship_bundle_observation",
    "validate_bundled_relationship_endpoints",
]
