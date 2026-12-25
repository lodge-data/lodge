"""Validation helpers for tabular ontology mapping configs."""

from __future__ import annotations

import uuid
from typing import Any

from sqlmodel import Session, col, select

from backend.core.tables.ingestion.column_schema import is_internal_column
from backend.models.knowledge.entity_type_definitions import STRATA
from backend.models.knowledge.identity_resolution import (
    RESOLUTION_STRATEGY_DISABLED,
    EntityResolutionContract,
)
from backend.models.tables.data_tables import DataTable
from backend.modules.ontology.identity_resolution.source_contracts.source_contracts import (
    SOURCE_IDENTITY_CONFIG_KEY,
    CompiledSourceIdentityContract,
    compile_tabular_source_identity_contract,
    reject_unknown_identity_keys,
)
from backend.modules.ontology.identity_resolution.types import (
    InvalidIdentityNamespaceError,
    InvalidResolutionContractError,
)
from backend.modules.ontology.semantic_fact_lift.contracts import (
    SemanticFactLiftConfigError,
    compile_semantic_fact_lift_specs,
)
from backend.modules.ontology.tabular_mapping.common import (
    _NAME_RE,
    _NAME_TEMPLATE_TOKEN_RE,
    MappingValidation,
    MappingValidationError,
    _is_lodge_metadata_column,
    schema_fingerprint,
)
from backend.modules.ontology.tabular_mapping.identifier_relationships import (
    ROW_REQUIRES_TARGET_KEY,
    row_requires_target,
)
from backend.modules.ontology.tabular_mapping.materialization.property_checks import (
    mapped_property_checks,
)
from backend.modules.ontology.tabular_mapping.observation_bindings import (
    validate_observation_bindings,
)
from backend.modules.ontology.tabular_mapping.valid_time import VALID_TIME_MAPPING_KEYS
from backend.modules.ontology.tabular_mapping.validation.fields import (
    _validate_columns,
    _validate_latest_recency_column,
    _validate_name_template,
    _validate_time_series_properties,
    normalize_aggregation,
    normalize_missing_source_row_policy,
    normalize_profile_consolidation_mode,
    normalize_property_provenance_mode,
)
from backend.modules.ontology.tabular_mapping.validation.identity_namespaces import (
    validate_identifier_claim_namespaces,
)
from backend.modules.ontology.tabular_mapping.validation.identity_quality import (
    validate_row_fact_identity_quality as _validate_row_fact_identity_quality,
)
from backend.modules.ontology.tabular_mapping.validation.relationships import (
    validate_relationship_mappings,
)
from backend.modules.ontology.tabular_mapping.validation.type_registry import (
    entity_type_exists,
    entity_type_stratum,
    relationship_type_exists,
)


def _validate_mapping_stratum(
    session: Session,
    *,
    datatable: DataTable,
    tenant_id: uuid.UUID | None,
    mapping_config: dict[str, Any],
    entity_type: str,
) -> None:
    """Declared stratum must be valid and agree with the registry.

    ``stratum`` is part of the mapping contract: whoever authors the
    mapping declares whether the table produces world things or process
    objects. A declaration that contradicts the registered type fails
    loudly here instead of surfacing later as an operation refusing its
    target.
    """
    declared = str(mapping_config.get("stratum") or "").strip()
    if not declared:
        return
    if declared not in STRATA:
        raise MappingValidationError(
            f"stratum {declared!r} is invalid; expected one of {sorted(STRATA)}."
        )
    registered = entity_type_stratum(
        session,
        project_id=datatable.project_id,
        tenant_id=tenant_id,
        name=entity_type,
    )
    if registered is not None and registered != declared:
        raise MappingValidationError(
            f"mapping declares stratum {declared!r} but entity type "
            f"{entity_type!r} is registered as {registered!r}. Change the "
            "declaration or redefine the entity type first."
        )


def validate_tabular_ontology_mapping(
    session: Session,
    *,
    datatable: DataTable,
    tenant_id: uuid.UUID | None,
    mapping_config: dict[str, Any],
    allow_stale_schema: bool = False,
    check_identity_quality: bool = True,
) -> MappingValidation:
    normalize_aggregation(mapping_config)
    normalize_missing_source_row_policy(mapping_config)
    entity_type = str(mapping_config.get("entity_type") or "").strip()
    if not entity_type_exists(
        session,
        project_id=datatable.project_id,
        tenant_id=tenant_id,
        name=entity_type,
    ):
        raise MappingValidationError(
            f"entity_type {entity_type!r} does not exist in this project ontology registry."
        )
    _validate_mapping_stratum(
        session,
        datatable=datatable,
        tenant_id=tenant_id,
        mapping_config=mapping_config,
        entity_type=entity_type,
    )
    aggregation = normalize_aggregation(mapping_config)
    entity_type_defers_read_models = _entity_type_defers_profiles_by_contract(
        session,
        project_id=datatable.project_id,
        tenant_id=tenant_id,
        entity_type=entity_type,
    )
    property_provenance_mode = normalize_property_provenance_mode(
        mapping_config,
        row_by_default=(entity_type_defers_read_models or aggregation == "time_series"),
    )
    profile_consolidation_mode = normalize_profile_consolidation_mode(
        mapping_config,
        defer_by_default=(entity_type_defers_read_models or aggregation == "time_series"),
    )
    expected_schema = mapping_config.get("schema_fingerprint")
    current_schema = schema_fingerprint(datatable)
    if expected_schema != current_schema and not allow_stale_schema:
        raise MappingValidationError(
            "Mapping was built for a different DataTable schema. Refresh the profile "
            "and approve a current mapping before materialization."
        )
    raw_identity = mapping_config.get("identity_columns")
    if not isinstance(raw_identity, list) or not all(isinstance(c, str) for c in raw_identity):
        raise MappingValidationError("identity_columns must be a list of column names.")
    identity_columns = _validate_columns(
        datatable,
        raw_identity,
        "identity_columns",
        allow_source_row_id=True,
    )
    raw_name = mapping_config.get("name_column")
    name_column = str(raw_name) if raw_name else None
    if name_column is not None:
        _validate_columns(datatable, [name_column], "name_column")
    name_template = _validate_name_template(mapping_config, datatable=datatable)
    name_template_tokens: tuple[str, ...] = (
        tuple(_NAME_TEMPLATE_TOKEN_RE.findall(name_template)) if name_template else ()
    )
    raw_props = mapping_config.get("property_mappings") or []
    if not isinstance(raw_props, list):
        raise MappingValidationError("property_mappings must be a list.")
    property_mappings: list[dict[str, str]] = []
    for idx, item in enumerate(raw_props):
        if not isinstance(item, dict):
            raise MappingValidationError(f"property_mappings[{idx}] must be an object.")
        prop = str(item.get("property") or "").strip()
        column = str(item.get("column") or "").strip()
        ptype = str(item.get("type") or "string").strip()
        if "temporal" in item and not isinstance(item["temporal"], bool):
            raise MappingValidationError(
                f"property_mappings[{idx}].temporal must be true or false."
            )
        if not _NAME_RE.match(prop):
            raise MappingValidationError(f"property_mappings[{idx}].property is invalid.")
        _validate_columns(datatable, [column], f"property_mappings[{idx}].column")
        if _is_lodge_metadata_column(column):
            raise MappingValidationError(
                f"property_mappings[{idx}].column {column!r} is Lodge metadata; "
                "choose a source data column instead."
            )
        # Superset of the EntityTypeDefinition library's PROPERTY_TYPES
        # (string, number, boolean, date, url, enum, geometry, json) plus
        # ``datetime``, which the LLM proposer emits. Approval-time
        # auto-create (_PROPERTY_TYPE_MAP_TO_DEFINITION) collapses
        # datetime->date for the library row, but the per-mapping config
        # keeps the richer type so downstream UI can distinguish a
        # timestamp column from a plain date.
        #
        # ``geometry`` is accepted because a geo binding of kind "wkt" or
        # "geojson" requires the property it names to be geometry-typed.
        # Without it, a column holding WKT or GeoJSON could only be mapped as
        # a string, which lands in value_text under an md5-hash index and is
        # structurally unqueryable -- so a GeoJSON feed could be ingested but
        # never placed on a map. The materializer already writes this
        # definition type; only this gate and the approval map omitted it.
        if ptype not in {
            "string",
            "number",
            "boolean",
            "date",
            "datetime",
            "json",
            "url",
            "enum",
            "geometry",
        }:
            raise MappingValidationError(f"property_mappings[{idx}].type {ptype!r} is invalid.")
        property_mappings.append({"property": prop, "column": column, "type": ptype})
    relationship_mappings = validate_relationship_mappings(
        session,
        datatable=datatable,
        tenant_id=tenant_id,
        mapping_config=mapping_config,
    )
    if aggregation != "row_per_entity" and any(
        row_requires_target(rel) for rel in relationship_mappings
    ):
        raise MappingValidationError(
            f"{ROW_REQUIRES_TARGET_KEY} decides whether one source row becomes one record, "
            f"so it requires aggregation row_per_entity, not {aggregation!r}."
        )
    try:
        semantic_fact_lifts = compile_semantic_fact_lift_specs(
            mapping_config,
            default_fact_entity_type=entity_type,
            relationship_type_exists=lambda relationship_type: relationship_type_exists(
                session,
                project_id=datatable.project_id,
                tenant_id=tenant_id,
                name=relationship_type,
            ),
        )
    except SemanticFactLiftConfigError as exc:
        raise MappingValidationError(str(exc)) from exc
    allow_blank_identity_values = bool(mapping_config.get("allow_blank_identity_values") is True)
    latest_recency_column = _validate_latest_recency_column(
        mapping_config,
        datatable=datatable,
        aggregation=aggregation,
        identity_columns=identity_columns,
    )
    time_series_properties = _validate_time_series_properties(
        mapping_config,
        datatable=datatable,
        aggregation=aggregation,
        identity_columns=identity_columns,
        property_mappings=property_mappings,
        name_column=name_column,
    )
    validate_observation_bindings(
        session,
        datatable=datatable,
        tenant_id=tenant_id,
        entity_type=entity_type,
        mapping_config=mapping_config,
    )
    source_identity_contract = _validate_source_identity_definition(mapping_config)
    validate_identifier_claim_namespaces(
        session,
        tenant_id=tenant_id,
        mapping_config=mapping_config,
    )
    if check_identity_quality:
        _validate_row_fact_identity_quality(
            session,
            datatable=datatable,
            entity_type=entity_type,
            aggregation=aggregation,
            identity_columns=identity_columns,
            name_column=name_column,
            property_mappings=property_mappings,
            name_template_tokens=name_template_tokens,
            source_identity_contract=source_identity_contract,
        )
    _reject_mapping_that_carries_no_facts(
        datatable=datatable,
        identity_columns=identity_columns,
        name_column=name_column,
        name_template_tokens=name_template_tokens,
        property_mappings=property_mappings,
        relationship_mappings=relationship_mappings,
        semantic_fact_lifts=semantic_fact_lifts,
        time_series_properties=time_series_properties,
        latest_recency_column=latest_recency_column,
        mapping_config=mapping_config,
    )
    row_filter = _validate_row_filter(mapping_config, datatable=datatable)
    return MappingValidation(
        entity_type=entity_type,
        identity_columns=identity_columns,
        name_column=name_column,
        property_mappings=property_mappings,
        relationship_mappings=relationship_mappings,
        semantic_fact_lifts=semantic_fact_lifts,
        aggregation=aggregation,
        allow_blank_identity_values=allow_blank_identity_values,
        latest_recency_column=latest_recency_column,
        time_series_properties=time_series_properties,
        name_template=name_template,
        name_template_tokens=name_template_tokens,
        property_provenance_mode=property_provenance_mode,
        profile_consolidation_mode=profile_consolidation_mode,
        row_filter=row_filter,
        property_checks=mapped_property_checks(
            session,
            project_id=datatable.project_id,
            tenant_id=tenant_id,
            entity_type=entity_type,
            property_mappings=property_mappings,
        ),
    )


def _validate_row_filter(mapping_config: dict[str, Any], *, datatable: DataTable) -> dict[str, Any]:
    raw = mapping_config.get("row_filter")
    if raw is None:
        return {}
    if not isinstance(raw, dict) or not raw:
        raise MappingValidationError("row_filter must be a non-empty object of column: value.")
    row_filter: dict[str, Any] = {}
    for column, value in raw.items():
        if not isinstance(column, str) or not column.strip():
            raise MappingValidationError("row_filter keys must be column names.")
        _validate_columns(datatable, [column], "row_filter")
        if isinstance(value, (dict, list)):
            raise MappingValidationError(f"row_filter.{column} must be a scalar value.")
        row_filter[column] = value
    return row_filter


def _reject_mapping_that_carries_no_facts(
    *,
    datatable: DataTable,
    identity_columns: list[str],
    name_column: str | None,
    name_template_tokens: tuple[str, ...],
    property_mappings: list[dict[str, str]],
    relationship_mappings: list[dict[str, Any]],
    semantic_fact_lifts: Any,
    time_series_properties: Any,
    latest_recency_column: str | None,
    mapping_config: dict[str, Any],
) -> None:
    """Refuse a mapping that would read a table and record nothing from it.

    A mapping with no properties, no relationships, and no fact lifts still
    validates and activates: it produces entities carrying an identity and a
    name and discards every other column. Nothing downstream can tell that
    apart from a table that genuinely had nothing else to say, so a mapping
    authored against the wrong schema -- or narrowed after a rejected one --
    reports success while representing none of the source's facts.

    A table whose columns are entirely consumed by identity, name, and
    time bookkeeping is a legitimate roster and passes: the test is whether
    anything was left on the floor, not whether a property count is nonzero.
    An author who means to discard the rest anyway (a parser artifact column,
    a field this entity genuinely should not carry) says so with
    ``allow_no_property_mappings``, following the same acknowledge-and-proceed
    shape as ``allow_blank_identity_values``.
    """
    if property_mappings or relationship_mappings or semantic_fact_lifts:
        return
    if time_series_properties:
        return
    if mapping_config.get("allow_no_property_mappings") is True:
        return
    consumed = {*identity_columns, *name_template_tokens}
    if name_column:
        consumed.add(name_column)
    if latest_recency_column:
        consumed.add(latest_recency_column)
    # Valid-time columns are bookkeeping the mapping already reads; a table
    # that spends its remaining columns on them is not discarding anything.
    for key in VALID_TIME_MAPPING_KEYS:
        column = str(mapping_config.get(key) or "").strip()
        if column:
            consumed.add(column)
    unmapped = [
        name
        for column in datatable.columns or []
        if isinstance(column, dict)
        and (name := str(column.get("name") or ""))
        and name not in consumed
        and not is_internal_column(name)
    ]
    if not unmapped:
        return
    shown = ", ".join(unmapped[:8])
    more = f", and {len(unmapped) - 8} more" if len(unmapped) > 8 else ""
    raise MappingValidationError(
        "This mapping records no facts: it declares no property_mappings, no "
        "relationship_mappings, and no semantic_fact_lifts, so every column "
        f"outside the identity and name would be discarded ({shown}{more}). "
        "Map the columns this entity should carry, or set "
        "allow_no_property_mappings: true if discarding them is intended."
    )


def _entity_type_defers_profiles_by_contract(
    session: Session, *, project_id: uuid.UUID, tenant_id: uuid.UUID | None, entity_type: str
) -> bool:
    stmt = (
        select(EntityResolutionContract.strategy)
        .where(col(EntityResolutionContract.project_id) == project_id)
        .where(col(EntityResolutionContract.entity_type_name) == entity_type)
        .where(col(EntityResolutionContract.enabled).is_(True))
        .order_by(col(EntityResolutionContract.version).desc(), col(EntityResolutionContract.id))
        .limit(1)
    )
    if tenant_id is None:
        stmt = stmt.where(col(EntityResolutionContract.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(EntityResolutionContract.tenant_id) == tenant_id)
    return session.scalar(stmt) == RESOLUTION_STRATEGY_DISABLED


def _validate_source_identity_definition(
    mapping_config: dict[str, Any],
) -> CompiledSourceIdentityContract | None:
    try:
        definition = mapping_config.get(SOURCE_IDENTITY_CONFIG_KEY)
        if isinstance(definition, dict):
            reject_unknown_identity_keys(definition)
        return compile_tabular_source_identity_contract(mapping_config=mapping_config)
    except (InvalidIdentityNamespaceError, InvalidResolutionContractError) as exc:
        raise MappingValidationError(str(exc)) from exc
