"""Materialize one source row into an entity and its evidence."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

from sqlmodel import Session

from backend.models.assets.edges import EmitterEnvelope
from backend.models.base import utcnow
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    EntityTabularContribution,
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.modules.ontology.projection.contract import (
    ProjectionEnvelope,
    generated_entity_projection_column_values,
)
from backend.modules.ontology.tabular_mapping.common import (
    MappingValidation,
    _entity_output_properties,
    _json_safe,
    _json_safe_scalar,
    _json_safe_source_row,
    _ResolvedRelationshipMapping,
)
from backend.modules.ontology.tabular_mapping.identifiers.claims import (
    TabularIdentifierClaimSpec,
    add_source_defined_identifier_claims_for_row,
)
from backend.modules.ontology.tabular_mapping.materialization.aggregate import (
    AGGREGATE_CONFLICT_COLUMNS,
    AGGREGATE_OBSERVED_VALUES,
)
from backend.modules.ontology.tabular_mapping.materialization.entities import upsert_tabular_entity
from backend.modules.ontology.tabular_mapping.materialization.existing_contributions import (
    ExistingContributionCache,
    contribution_id_for_scope,
)
from backend.modules.ontology.tabular_mapping.materialization.existing_entities import (
    ExistingEntityCache,
)
from backend.modules.ontology.tabular_mapping.materialization.existing_relationships import (
    ExistingRelationshipCache,
)
from backend.modules.ontology.tabular_mapping.materialization.keys import (
    _identity_values,
    _row_key,
)
from backend.modules.ontology.tabular_mapping.materialization.relationship_buffers import (
    entity_tabular_entity_contribution_value,
)
from backend.modules.ontology.tabular_mapping.materialization.row_relationships import (
    materialize_row_relationships,
)
from backend.modules.ontology.tabular_mapping.materialization.row_values import (
    mapped_property_value,
)
from backend.modules.ontology.tabular_mapping.materialization.state import MaterializedRows
from backend.modules.ontology.tabular_mapping.materialization.time_series_shadow_store import (
    TimeSeriesShadowLookup,
    time_series_shadows_for_row,
)
from backend.modules.ontology.tabular_mapping.validation.fields import _render_canonical_name


def materialize_one_row(
    session: Session,
    *,
    row_index: int,
    row: dict[str, Any],
    mapping: TabularOntologyMapping,
    datatable: DataTable,
    run: TabularOntologyMaterializationRun,
    validation: MappingValidation,
    tenant_id: uuid.UUID | None,
    actor_id: uuid.UUID | None,
    relationship_projection_enabled: bool,
    lineage_emitter: EmitterEnvelope,
    projection_envelope: ProjectionEnvelope,
    relationship_projection_envelope: ProjectionEnvelope,
    existing: ExistingContributionCache,
    existing_entities_by_id: ExistingEntityCache,
    relationship_cache: ExistingRelationshipCache,
    relationship_contribution_ids: dict[str, uuid.UUID],
    resolved_relationship_mappings: list[_ResolvedRelationshipMapping],
    identifier_claim_specs: list[TabularIdentifierClaimSpec],
    identifier_namespaces: dict[str, Any],
    ts_shadow_by_row_key: TimeSeriesShadowLookup | None,
    trust_prepared_time_series_shadows: bool = False,
    result: MaterializedRows,
    defer_entity_lineage: bool,
    set_based_property_provenance: bool = False,
    source_column_names: list[str],
    projection_values_cache: dict[tuple[str, ...], dict[str, Any]],
    tabular_base: dict[str, Any],
    name_template_parts: tuple[str, ...] = (),
    native_source_rows: bool = False,
    drain_batch: Callable[[MaterializedRows], None] | None = None,
    resolved_entity_id: uuid.UUID | None = None,
) -> None:
    source_row = _json_safe_source_row(row, source_column_names, assume_native=native_source_rows)
    identities = _identity_values(
        row,
        validation.identity_columns,
        allow_blank_values=validation.allow_blank_identity_values,
    )
    row_key = _row_key(datatable.id, identities)
    result.seen_entity_keys.add(row_key)
    canonical_name = _render_canonical_name(
        row=row,
        identities=identities,
        name_template=validation.name_template,
        name_column=validation.name_column,
        name_template_tokens=validation.name_template_tokens,
        name_template_parts=name_template_parts,
    )
    checks = validation.property_checks
    properties = {
        item["property"]: mapped_property_value(
            row.get(item["column"]), item, checks.get(item["property"])
        )
        for item in validation.property_mappings
    }
    for prop, value in time_series_shadows_for_row(
        row,
        row_key=row_key,
        lookup=ts_shadow_by_row_key,
        trust_prepared=trust_prepared_time_series_shadows,
    ).items():
        if value not in (None, ""):
            properties[prop] = _json_safe_scalar(value)
    properties["_tabular"] = {
        **tabular_base,
        "row_key": row_key,
        "identity": identities,
    }
    aggregate_conflicts = row.get(AGGREGATE_CONFLICT_COLUMNS)
    if isinstance(aggregate_conflicts, list) and aggregate_conflicts:
        properties["_tabular"]["aggregate_conflict_columns"] = [
            str(column) for column in aggregate_conflicts
        ]
        observed_values = row.get(AGGREGATE_OBSERVED_VALUES)
        if isinstance(observed_values, dict):
            properties["_tabular"]["aggregate_observed_values"] = _json_safe(observed_values)
    if validation.time_series_properties:
        properties["_tabular"]["time_series_properties"] = sorted(
            str(spec["property"]) for spec in validation.time_series_properties
        )
    prior = existing.get(row_key)
    entity_output_properties = _entity_output_properties(
        properties, derived=validation.time_series_property_names
    )
    projection_cache_key = tuple(entity_output_properties)
    projection_column_values = projection_values_cache.get(projection_cache_key)
    if projection_column_values is None:
        projection_column_values = generated_entity_projection_column_values(
            projection_envelope,
            properties=entity_output_properties,
        )
        projection_values_cache[projection_cache_key] = projection_column_values
    entity, entity_created = upsert_tabular_entity(
        session,
        mapping=mapping,
        datatable=datatable,
        validation=validation,
        tenant_id=tenant_id,
        prior=prior,
        existing_entities_by_id=existing_entities_by_id,
        canonical_name=canonical_name,
        properties=properties,
        projection_envelope=projection_envelope,
        projection_column_values=projection_column_values,
        resolved_entity_id=resolved_entity_id,
    )
    entity_changed = not entity_created and session.is_modified(entity, include_collections=True)
    contribution_id = contribution_id_for_scope(
        prior,
        mapping_id=mapping.id,
        project_branch_id=projection_envelope.project_branch_id,
        session=session,
    )
    entity_contribution: EntityTabularContribution | None = None
    needs_orm_contribution = identifier_claim_specs or (
        validation.property_provenance_mode == "property" and not set_based_property_provenance
    )
    if needs_orm_contribution:
        contribution_now = utcnow()
        entity_contribution = EntityTabularContribution.model_construct(
            id=contribution_id,
            created_at=contribution_now,
            updated_at=contribution_now,
            tenant_id=tenant_id,
            project_id=mapping.project_id,
            project_branch_id=projection_envelope.project_branch_id,
            datatable_id=datatable.id,
            mapping_id=mapping.id,
            materialization_run_id=run.id,
            entity_id=entity.id,
            relationship_id=None,
            source_transaction_id=datatable.live_transaction_id,
            row_key=row_key,
            relationship_key=None,
            source_columns=source_row,
            identity_values=identities,
            error=None,
            **projection_column_values,
        )
        result.pending_tabular_contributions.append(entity_contribution)
        result.identifier_claim_count += add_source_defined_identifier_claims_for_row(
            session,
            specs=identifier_claim_specs,
            namespaces=identifier_namespaces,
            row=row,
            entity=entity,
            contribution=entity_contribution,
            projection_envelope=projection_envelope,
            pending_values=result.pending_identifier_claim_values,
        )
    else:
        entity_contribution_id = contribution_id
        result.pending_tabular_contribution_values.append(
            entity_tabular_entity_contribution_value(
                tenant_id=tenant_id,
                project_id=mapping.project_id,
                datatable_id=datatable.id,
                mapping_id=mapping.id,
                materialization_run_id=run.id,
                entity_id=entity.id,
                source_transaction_id=datatable.live_transaction_id,
                row_key=row_key,
                source_columns=source_row,
                identity_values=identities,
                projection_envelope=projection_envelope,
                output_properties=entity_output_properties,
                contribution_id=entity_contribution_id,
            )
        )
    if entity_contribution is not None:
        entity_contribution_id = entity_contribution.id
    if validation.property_provenance_mode == "property" and not set_based_property_provenance:
        if entity_contribution is None:
            raise RuntimeError("property provenance requires ORM entity contribution")
        result.pending_entity_property_provenance.append(
            (entity_contribution, entity, row, row_key, identities, canonical_name)
        )
    if entity_created:
        result.pending_new_entities.append(entity)
    result.entity_count += 1
    result.record_materialized_entity(
        row_key=row_key,
        entity=entity,
        identities=identities,
        identity_filter={**identities, **validation.row_filter},
        contribution_id=entity_contribution_id,
        is_new=entity_created,
        changed=entity_changed,
    )
    if relationship_projection_enabled:
        materialize_row_relationships(
            session,
            row=row,
            row_index=row_index,
            mapping=mapping,
            datatable=datatable,
            run_id=run.id,
            entity=entity,
            row_key=row_key,
            identities=identities,
            validation=validation,
            tenant_id=tenant_id,
            actor_id=actor_id,
            lineage_emitter=lineage_emitter,
            existing=existing,
            existing_entities_by_id=existing_entities_by_id,
            entity_projection_envelope=projection_envelope,
            relationship_projection_envelope=relationship_projection_envelope,
            source_row=source_row,
            relationship_cache=relationship_cache,
            relationship_contribution_ids=relationship_contribution_ids,
            resolved_relationship_mappings=resolved_relationship_mappings,
            entity_created=entity_created,
            entity_tabular_contribution_id=entity_contribution_id,
            result=result,
            drain_batch=drain_batch,
        )
