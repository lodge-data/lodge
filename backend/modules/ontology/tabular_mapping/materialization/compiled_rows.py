"""Pure compiler for the common new-row bundled materialization shape."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from sqlmodel import Session

from backend.models.assets.edges import EmitterEnvelope
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.modules.ontology.projection.contract import ProjectionEnvelope
from backend.modules.ontology.tabular_mapping.common import (
    MappingValidation,
    _entity_output_properties,
    _EntityEndpointRef,
    _json_safe_scalar,
    _json_safe_source_row,
    _ResolvedRelationshipMapping,
)
from backend.modules.ontology.tabular_mapping.foreign_targets import TARGET_PROJECT_KEY
from backend.modules.ontology.tabular_mapping.identifier_relationships import (
    identifier_target_namespace,
)
from backend.modules.ontology.tabular_mapping.identifiers.claims import (
    TabularIdentifierClaimSpec,
    add_source_defined_identifier_claims_for_row,
)
from backend.modules.ontology.tabular_mapping.materialization.compiled_relationship_bundles import (
    compile_bundled_relationship_edges,
)
from backend.modules.ontology.tabular_mapping.materialization.entities import (
    new_tabular_entity_values,
)
from backend.modules.ontology.tabular_mapping.materialization.entity_reuse import (
    record_reused_entity,
)
from backend.modules.ontology.tabular_mapping.materialization.existing_contributions import (
    ExistingContribution,
    contribution_id_for_scope,
    prior_in_scope,
)
from backend.modules.ontology.tabular_mapping.materialization.keys import (
    _identity_values,
    _row_key,
    _row_key_with_datatable_prefix,
)
from backend.modules.ontology.tabular_mapping.materialization.property_checks import (
    MappedPropertyCheck,
)
from backend.modules.ontology.tabular_mapping.materialization.relationship_buffers import (
    entity_tabular_entity_contribution_value,
)
from backend.modules.ontology.tabular_mapping.materialization.relationship_targets import (
    resolved_mapping_is_self_referential,
)
from backend.modules.ontology.tabular_mapping.materialization.row_errors import RowDataError
from backend.modules.ontology.tabular_mapping.materialization.row_values import (
    mapped_property_value,
)
from backend.modules.ontology.tabular_mapping.materialization.state import MaterializedRows
from backend.modules.ontology.tabular_mapping.materialization.time_series_shadow_store import (
    TimeSeriesShadowLookup,
    time_series_shadows_for_row,
)
from backend.modules.ontology.tabular_mapping.validation.fields import _render_canonical_name

#: Aggregations whose entity rows the compiler understands: one entity per
#: row, or one representative row per identity. ``aggregate_per_identity``
#: remains excluded because its conflict metadata is built from every source
#: row and relationships must also replay that full source stream.
COMPILABLE_AGGREGATIONS = frozenset({"row_per_entity", "latest_per_identity", "time_series"})


@dataclass(frozen=True)
class PreparedCompiledRow:
    """Window-local immutable products shared by the row compiler stages.

    The source reader yields ordinary dictionaries for compatibility with the
    fallback path. Preparing this small record once per window avoids looking
    up every mapping column again when the entity, contribution, and edge
    products are assembled. ``source_row`` may alias ``row`` for native source
    schemas; neither is mutated by the compiler.
    """

    row: dict[str, Any]
    source_row: dict[str, Any]
    identities: dict[str, Any]
    row_key: str
    canonical_name: str
    properties: dict[str, Any]


@dataclass(frozen=True)
class CompiledRowPlan:
    """Immutable mapping-column plan reused by every row in a run."""

    #: (property, column, mapping item, the column's type check or None).
    property_mappings: tuple[tuple[str, str, dict[str, Any], MappedPropertyCheck | None], ...]

    @classmethod
    def for_validation(cls, validation: MappingValidation) -> CompiledRowPlan:
        return cls(
            property_mappings=tuple(
                (
                    str(item["property"]),
                    str(item["column"]),
                    item,
                    validation.property_checks.get(str(item["property"])),
                )
                for item in validation.property_mappings
            )
        )


@dataclass(frozen=True)
class CompiledRowPreparationError:
    """A row-local preparation failure with its already-known identity key."""

    error: RowDataError
    row_key: str | None


def prepare_compiled_row_batch(
    rows: list[dict[str, Any]],
    *,
    validation: MappingValidation,
    source_column_names: list[str],
    row_key_prefix: str,
    native_source_rows: bool,
    name_template_parts: tuple[str, ...] = (),
    plan: CompiledRowPlan | None = None,
) -> dict[int, PreparedCompiledRow | CompiledRowPreparationError]:
    """Build reusable row products for one bounded compiler window.

    Only ``RowDataError`` is converted into a row result. Unexpected errors
    propagate so programmer, database, and boundary failures cannot be hidden
    as a partial materialization. Static properties are normalized here; the
    optional time-series shadow remains in the compiler because its lookup is
    prefetched after this preparation pass.
    """

    prepared: dict[int, PreparedCompiledRow | CompiledRowPreparationError] = {}
    property_mappings = (plan or CompiledRowPlan.for_validation(validation)).property_mappings
    for offset, row in enumerate(rows):
        identities: dict[str, Any] | None = None
        row_key: str | None = None
        try:
            identities = _identity_values(
                row,
                validation.identity_columns,
                allow_blank_values=validation.allow_blank_identity_values,
            )
            row_key = _row_key_with_datatable_prefix(row_key_prefix, identities)
            source_row = _json_safe_source_row(
                row, source_column_names, assume_native=native_source_rows
            )
            canonical_name = _render_canonical_name(
                row=row,
                identities=identities,
                name_template=validation.name_template,
                name_column=validation.name_column,
                name_template_tokens=validation.name_template_tokens,
                name_template_parts=name_template_parts,
            )
            properties: dict[str, Any] = {}
            for property_name, column, item, check in property_mappings:
                raw_value = row.get(column)
                properties[property_name] = mapped_property_value(raw_value, item, check)
            prepared[offset] = PreparedCompiledRow(
                row=row,
                source_row=source_row,
                identities=identities,
                row_key=row_key,
                canonical_name=canonical_name,
                properties=properties,
            )
        except RowDataError as exc:
            prepared[offset] = CompiledRowPreparationError(error=exc, row_key=row_key)
    return prepared


def can_compile_new_bundled_rows(
    *,
    relationship_ledger_mode: str,
    validation: MappingValidation,
    mapping_id: uuid.UUID,
    projection_envelope: ProjectionEnvelope,
    relationship_projection_envelope: ProjectionEnvelope,
    relationship_projection_enabled: bool,
    resolved_relationship_mappings: list[_ResolvedRelationshipMapping],
    ts_shadow_by_row_key: TimeSeriesShadowLookup | None,
    priors_owned_by_branch: Callable[[], bool] = lambda: True,
) -> bool:
    """Fail closed unless every row can use the side-effect-free compiler.

    ``ts_shadow_by_row_key`` stays in the signature for its callers; the
    compiler merges shadows itself, so their presence no longer disqualifies.
    """

    del ts_shadow_by_row_key

    # A branch run compiles only while every prior entity it may update is
    # the branch's own row: the set-based update writes by id, and a Main
    # row must be forked through ensure_branch_entity, which is the ORM
    # path's job.
    if (
        relationship_ledger_mode != "bundled"
        or validation.aggregation not in COMPILABLE_AGGREGATIONS
        or (
            validation.aggregation == "latest_per_identity" and not validation.latest_recency_column
        )
        or (validation.aggregation == "time_series" and not validation.time_series_properties)
        or validation.property_provenance_mode != "row"
        or projection_envelope.project_branch_id
        != relationship_projection_envelope.project_branch_id
        or not relationship_projection_enabled
        or len(resolved_relationship_mappings) != len(validation.relationship_mappings)
    ):
        return False
    for resolved in resolved_relationship_mappings:
        rel = resolved.relationship
        # A target mapping on this same table is fine when it is another
        # mapping (venues derived from the games table): its entities already
        # exist and index by identity like any other direct target. Only a
        # true self-reference, whose targets this run is still creating, needs
        # the per-row path's deferred pass.
        if (
            resolved_mapping_is_self_referential(resolved, mapping_id=mapping_id)
            or rel.get("unresolved_target_policy", "skip") != "skip"
            or rel.get(TARGET_PROJECT_KEY)
            # Identifier targets resolve per write window on the row path.
            or identifier_target_namespace(rel) is not None
            or (
                resolved.join_targets is None
                and resolved.direct_target_entities_by_identity is None
            )
        ):
            return False
    # The only check that touches the database runs last, after every
    # cheap disqualifier.
    return priors_owned_by_branch()


def compile_new_bundled_row(
    *,
    session: Session,
    row: dict[str, Any],
    row_index: int,
    mapping: TabularOntologyMapping,
    datatable: DataTable,
    run: TabularOntologyMaterializationRun,
    validation: MappingValidation,
    tenant_id: uuid.UUID | None,
    actor_id: uuid.UUID | None,
    lineage_emitter: EmitterEnvelope,
    projection_envelope: ProjectionEnvelope,
    relationship_projection_envelope: ProjectionEnvelope,
    resolved_relationship_mappings: list[_ResolvedRelationshipMapping],
    result: MaterializedRows,
    defer_entity_lineage: bool,
    source_column_names: list[str],
    projection_column_values: dict[str, Any],
    tabular_base: dict[str, Any],
    identifier_claim_specs: list[TabularIdentifierClaimSpec],
    identifier_namespaces: dict[str, Any],
    existing: dict[str, ExistingContribution],
    ts_shadow_by_row_key: TimeSeriesShadowLookup | None = None,
    trust_prepared_time_series_shadows: bool = False,
    time_series_property_names: list[str] | None = None,
    name_template_parts: tuple[str, ...] = (),
    row_key_prefix: str | None = None,
    native_source_rows: bool = False,
    precomputed_identity: dict[str, Any] | None = None,
    precomputed_row_key: str | None = None,
    prepared: PreparedCompiledRow | None = None,
    plan: CompiledRowPlan | None = None,
    reuse_existing: bool = False,
) -> None:
    """Compile one new row without ORM edge, locator, or provenance objects.

    ``time_series_property_names`` is the run-constant sorted name list the
    caller hoists out of its row loop.
    """

    if prepared is not None:
        source_row = prepared.source_row
        identities = prepared.identities
        row_key = prepared.row_key
        canonical_name = prepared.canonical_name
        properties = dict(prepared.properties)
    else:
        source_row = _json_safe_source_row(
            row, source_column_names, assume_native=native_source_rows
        )
        identities = precomputed_identity or _identity_values(
            row,
            validation.identity_columns,
            allow_blank_values=validation.allow_blank_identity_values,
        )
        row_key = precomputed_row_key or (
            _row_key_with_datatable_prefix(row_key_prefix, identities)
            if row_key_prefix is not None
            else _row_key(datatable.id, identities)
        )
        canonical_name = _render_canonical_name(
            row=row,
            identities=identities,
            name_template=validation.name_template,
            name_column=validation.name_column,
            name_template_tokens=validation.name_template_tokens,
            name_template_parts=name_template_parts,
        )
        properties = {}
        property_mappings = (plan or CompiledRowPlan.for_validation(validation)).property_mappings
        for property_name, column, item, check in property_mappings:
            raw_value = row.get(column)
            properties[property_name] = mapped_property_value(raw_value, item, check)
    # Once the source identity is known, a later compile failure must preserve
    # the row's prior output just like the ORM path does. The failed key is
    # flushed to scratch even though no entity row follows it.
    result.seen_entity_keys.add(row_key)
    prior = existing.get(row_key)
    if (
        reuse_existing
        and prior is not None
        and prior.id is not None
        and prior.entity_id is not None
        and prior.mapping_id == mapping.id
        and prior_in_scope(prior, projection_envelope.project_branch_id, session)
    ):
        entity = record_reused_entity(
            session=session,
            row=row,
            row_key=row_key,
            identities=identities,
            prior=prior,
            mapping=mapping,
            datatable=datatable,
            validation=validation,
            projection_envelope=projection_envelope,
            result=result,
            identifier_claim_specs=identifier_claim_specs,
            identifier_namespaces=identifier_namespaces,
        )
        if not resolved_relationship_mappings:
            compile_bundled_relationship_edges(
                row=row,
                source_row=source_row,
                row_key=row_key,
                row_index=row_index,
                entity=entity,
                mapping=mapping,
                validation=validation,
                projection_envelope=projection_envelope,
                relationship_projection_envelope=relationship_projection_envelope,
                resolved_relationship_mappings=resolved_relationship_mappings,
                result=result,
            )
        return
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
    if time_series_property_names:
        properties["_tabular"]["time_series_properties"] = time_series_property_names
    prior = existing.get(row_key)
    prior_entity_id = prior.entity_id if prior is not None else None
    entity_created = prior_entity_id is None
    entity_values = new_tabular_entity_values(
        mapping=mapping,
        datatable=datatable,
        validation=validation,
        canonical_name=canonical_name,
        properties=properties,
        projection_envelope=projection_envelope,
        projection_column_values=projection_column_values,
        entity_id=prior_entity_id,
    )
    entity = _EntityEndpointRef(
        id=entity_values["id"],
        project_id=entity_values["project_id"],
        tenant_id=entity_values["tenant_id"],
        entity_type=entity_values["entity_type"],
    )
    if entity_created:
        result.pending_new_entity_values.append(entity_values)
    else:
        result.pending_existing_entity_update_values.append(entity_values)
    contribution_id = contribution_id_for_scope(
        prior,
        mapping_id=mapping.id,
        project_branch_id=projection_envelope.project_branch_id,
        session=session,
    )
    if identifier_claim_specs:
        contribution = entity_tabular_entity_contribution_value(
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
            output_properties=(),
            contribution_id=contribution_id,
            projection_column_values=projection_column_values,
        )
        result.pending_tabular_contribution_values.append(contribution)
        result.identifier_claim_count += add_source_defined_identifier_claims_for_row(
            session,
            specs=identifier_claim_specs,
            namespaces=identifier_namespaces,
            row=row,
            entity=entity,
            contribution=contribution,
            projection_envelope=projection_envelope,
            pending_values=result.pending_identifier_claim_values,
        )
    else:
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
                output_properties=_entity_output_properties(
                    properties, derived=validation.time_series_property_names
                ),
                contribution_id=contribution_id,
            )
        )
    result.entity_count += 1
    result.record_materialized_entity(
        row_key=row_key,
        entity=entity,
        identities=identities,
        identity_filter={**identities, **validation.row_filter},
        contribution_id=contribution_id,
        is_new=entity_created,
        compiled_existing=not entity_created,
    )
    if resolved_relationship_mappings:
        # The native relationship pass joins the already-persisted entity
        # dimension after this bounded entity pass. Aggregate/time-series
        # mappings feed it every source observation; row-per-entity mappings
        # feed it these representative rows. Neither shape needs Python edge
        # compilation here.
        return

    compile_bundled_relationship_edges(
        row=row,
        source_row=source_row,
        row_key=row_key,
        row_index=row_index,
        entity=entity,
        mapping=mapping,
        validation=validation,
        projection_envelope=projection_envelope,
        relationship_projection_envelope=relationship_projection_envelope,
        resolved_relationship_mappings=resolved_relationship_mappings,
        result=result,
    )


__all__ = [
    "CompiledRowPreparationError",
    "CompiledRowPlan",
    "PreparedCompiledRow",
    "can_compile_new_bundled_rows",
    "compile_new_bundled_row",
    "prepare_compiled_row_batch",
]
