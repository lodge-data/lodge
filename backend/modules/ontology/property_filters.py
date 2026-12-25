"""Server-side property filters over the typed sidecar table.

Wire format: repeated ``prop`` query params, each ``key:op:value`` /
``key:op:value:value2`` (between) / ``key:in:v1,v2,v3``. Because ``:`` and
``,`` are structural delimiters, each key/value part is percent-encoded by
the client and unquoted here after splitting, so values like "Madison, WI"
round-trip losslessly. Plain unencoded parts pass through ``unquote``
unchanged.

The typed predicate for a key comes from the project's CANONICAL property
definition (``ontology_property_definitions``): number -> ``value_number``,
date -> ``value_date``, boolean -> ``value_boolean``, everything else (and
keys without a canonical definition) -> ``value_text``. ``contains`` always
probes ``value_text`` (ILIKE) and ``exists`` needs no value predicate, so
dirty/unparsed values stay reachable as text. Boolean ``in`` filters also
probe ``value_text``: multi facets serve boolean rows' raw text (including
unparsed rows), so membership must round-trip the exact facet values; only
eq-style boolean ops parse the value, using the writer's word set.
"""

from __future__ import annotations

import hashlib
import json
import math
import uuid
from dataclasses import dataclass
from datetime import date
from typing import Any, Literal, Mapping, Sequence

from sqlalchemy import (
    ColumnElement,
    SQLColumnExpression,
    and_,
    cast,
    exists,
    false,
    func,
    literal,
    or_,
    select,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import col

from backend.core.security.sql_safety import escape_ilike, validate_identifier
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.ontology_property_values import OntologyPropertyValue
from backend.modules.assets.types import AssetKind
from backend.modules.ontology.property_filter_parsing import (
    MAX_PROPERTY_FILTERS,
    NEGATED_PROPERTY_FILTER_OPS,
    VALID_PROPERTY_FILTER_OPS,
    PropertyFilter,
    parse_property_filters,
)
from backend.modules.ontology.property_filter_sql import (
    scoped_property_value_predicate,
    set_based_property_filter_sql,
)
from backend.modules.ontology.property_values.definitions import PropertyDefinition
from backend.modules.ontology.property_values.parsing import (
    BOOLEAN_FALSE_WORDS,
    BOOLEAN_TRUE_WORDS,
)
from backend.modules.ontology.property_values.scope import (
    visible_property_clause,
    visible_property_sql,
)
from backend.modules.permissions.data_access.operation_gate import operation_admitted_sql
from backend.modules.permissions.data_access.rules import AccessOperation

# Exact categorical values use a covering btree that excludes large text
# values, which cannot safely be btree keys. Longer values retain the compact
# digest index and an exact heap recheck.
SHORT_TEXT_INDEX_BYTES = 512

#: Every entity id of the bound ``:project_id`` the caller can read: the candidate
#: set an operation gate probes once per statement.
PROJECT_ENTITY_IDS_SQL = (
    "SELECT operation_candidate.id FROM entities operation_candidate "
    "WHERE operation_candidate.project_id = :project_id"
)
PROJECT_RELATIONSHIP_IDS_SQL = (
    "SELECT operation_candidate.id FROM entity_relationships operation_candidate "
    "WHERE operation_candidate.project_id = :project_id"
)


@dataclass(frozen=True)
class _ResolvedFilter:
    key: str
    op: str
    # None for ``exists`` (no value predicate).
    column: str | None
    values: list[Any]


def _parse_boolean(key: str, raw: str) -> bool:
    # Same word set the sidecar writer parses with, so every stored
    # value_boolean is reachable by the words that produced it.
    low = raw.strip().lower()
    if low in BOOLEAN_TRUE_WORDS:
        return True
    if low in BOOLEAN_FALSE_WORDS:
        return False
    raise ValueError(
        f"Property filter on {key!r}: expected a boolean value (true/false), got {raw!r}"
    )


def _parse_typed_value(key: str, value_type: str, raw: str) -> Any:
    if value_type == "number":
        try:
            value = float(raw)
            if not math.isfinite(value):
                raise ValueError("number must be finite")
            return value
        except ValueError as exc:
            raise ValueError(f"Property filter on {key!r}: expected a number, got {raw!r}") from exc
    if value_type == "date":
        try:
            return date.fromisoformat(raw)
        except ValueError as exc:
            raise ValueError(
                f"Property filter on {key!r}: expected an ISO date (YYYY-MM-DD), got {raw!r}"
            ) from exc
    if value_type == "boolean":
        return _parse_boolean(key, raw)
    return raw


# Which sidecar column holds a canonical property's typed value; text otherwise.
# Shared with ordering so a property is sortable exactly when it is filterable.
TYPED_SIDECAR_COLUMNS = {
    "number": "value_number",
    "date": "value_date",
    "boolean": "value_boolean",
}


def _text_hash(value: Any) -> str:
    if not isinstance(value, str):
        raise ValueError("text property filters require string values")
    return hashlib.md5(value.encode("utf-8"), usedforsecurity=False).hexdigest()


def text_property_match_clause(
    column: SQLColumnExpression[Any], values: Sequence[str]
) -> ColumnElement[bool]:
    """Use the covering short-text index, falling back for large values."""

    if not values:
        return false()
    short = [value for value in values if len(value.encode("utf-8")) <= SHORT_TEXT_INDEX_BYTES]
    long = [value for value in values if value not in short]
    clauses: list[ColumnElement[bool]] = []
    if short:
        clauses.append(
            and_(
                func.octet_length(column) <= SHORT_TEXT_INDEX_BYTES,
                column == short[0] if len(short) == 1 else column.in_(short),
            )
        )
    if long:
        hashes = [_text_hash(value) for value in long]
        digest = func.md5(column)
        clauses.append(
            and_(
                func.octet_length(column) > SHORT_TEXT_INDEX_BYTES,
                digest == hashes[0] if len(long) == 1 else digest.in_(hashes),
                column == long[0] if len(long) == 1 else column.in_(long),
            )
        )
    return clauses[0] if len(clauses) == 1 else or_(*clauses)


def _resolve_filter(
    property_filter: PropertyFilter,
    definitions_by_name: Mapping[str, PropertyDefinition],
) -> _ResolvedFilter:
    key = property_filter.key
    op = NEGATED_PROPERTY_FILTER_OPS.get(property_filter.op, property_filter.op)
    if op not in VALID_PROPERTY_FILTER_OPS:
        raise ValueError(f"Property filter on {key!r}: unsupported op {op!r}")
    if op == "exists":
        return _ResolvedFilter(key=key, op=op, column=None, values=[])
    if op == "contains":
        pattern = f"%{escape_ilike(property_filter.values[0])}%"
        return _ResolvedFilter(key=key, op=op, column="value_text", values=[pattern])
    definition = definitions_by_name.get(key)
    value_type = definition.value_type if definition is not None else "string"
    if value_type == "boolean" and op == "in":
        # Multi facets serve boolean rows' raw value_text (parsed AND
        # unparsed), so membership filters must match that text form: parsing
        # would 422 on facet values like "Y" and lose unparsed rows entirely.
        return _ResolvedFilter(
            key=key,
            op=op,
            column="value_text",
            values=list(property_filter.values),
        )
    column = TYPED_SIDECAR_COLUMNS.get(value_type, "value_text")
    values = [_parse_typed_value(key, value_type, raw) for raw in property_filter.values]
    return _ResolvedFilter(key=key, op=op, column=column, values=values)


def build_property_filter_clause(
    filters: Sequence[PropertyFilter],
    *,
    target: Literal["entity", "relationship"],
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    definitions_by_name: Mapping[str, PropertyDefinition],
    operation: AccessOperation = "read",
) -> list[ColumnElement[bool]]:
    """One correlated EXISTS clause per filter; the caller ANDs them.

    Row-level security withholds every value row of a record whose protected
    value the caller may not read, so a filter cannot match on it. A non-read
    ``operation`` (or a public read) additionally never matches a property
    that operation may not use.
    """

    if target == "entity":
        correlation = col(OntologyPropertyValue.entity_id) == col(Entity.id)
        owner_project = col(Entity.project_id)
        owner_id = "entities.id"
        owner_kind = AssetKind.ENTITY
        owner_candidates = PROJECT_ENTITY_IDS_SQL
    else:
        correlation = col(OntologyPropertyValue.relationship_id) == col(EntityRelationship.id)
        owner_project = col(EntityRelationship.project_id)
        owner_id = "entity_relationships.id"
        owner_kind = AssetKind.RELATIONSHIP
        owner_candidates = PROJECT_RELATIONSHIP_IDS_SQL
    # Match-or-NULL, mirroring entity visibility for legacy data: typed rows
    # are stamped with the entity's tenant at sync time, so rows synced before
    # a tenant backfill carry NULL while their entity is tenanted. Exact-match
    # would make those entities permanently unfilterable. Safe because the
    # probe is correlated to the enclosing (already tenant-scoped) entity row.
    tenant_clause = (
        col(OntologyPropertyValue.tenant_id).is_(None)
        if tenant_id is None
        else or_(
            col(OntologyPropertyValue.tenant_id).is_(None),
            col(OntologyPropertyValue.tenant_id) == tenant_id,
        )
    )
    clauses: list[ColumnElement[bool]] = []
    # Callers combine several calls in one statement (one per OR-group), so the
    # gate's bind names are unique per call, never only per position.
    call_token = uuid.uuid4().hex[:12]
    for index, property_filter in enumerate(filters):
        resolved = _resolve_filter(property_filter, definitions_by_name)
        prefix = f"filter_operation_{call_token}_{index}"
        operation_guard, operation_params = operation_admitted_sql(
            kind=owner_kind,
            id_sql=owner_id,
            candidate_ids_sql=owner_candidates.replace(":project_id", f":{prefix}_project"),
            operation=operation,
            prefix=prefix,
            project_param=f"{prefix}_project",
            property_param=f"{prefix}_key",
        )
        probe = (
            select(literal(1))
            .select_from(OntologyPropertyValue)
            .where(
                correlation,
                visible_property_clause(target=target, tenant_id=tenant_id),
                # Redundant (a value row shares its owner's project) and kept
                # opaque on purpose: as an indexable equality the planner took
                # the project_id index -- a small project is estimated at ~1 row
                # of this very large table -- and re-read the project's whole
                # value set per entity (seconds for a page of entities). Opaque,
                # the probe uses the (entity_id, property_name) index.
                (col(OntologyPropertyValue.project_id) == owner_project).is_not(False),
                tenant_clause,
                col(OntologyPropertyValue.property_name) == resolved.key,
            )
        )
        if operation_params:
            probe = probe.where(
                text(operation_guard).bindparams(
                    **operation_params,
                    **{f"{prefix}_project": project_id, f"{prefix}_key": resolved.key},
                )
            )
        if resolved.column is not None:
            probe = probe.where(
                col(OntologyPropertyValue.id).in_(
                    select(
                        func.lodge_property_value_candidate_ids(
                            project_id,
                            resolved.key,
                            resolved.column,
                            resolved.op,
                            cast(
                                literal(json.dumps(resolved.values, default=str, allow_nan=False)),
                                JSONB,
                            ),
                            target,
                        )
                    )
                )
            )
        clause: ColumnElement[bool] = exists(probe)
        if property_filter.op in NEGATED_PROPERTY_FILTER_OPS:
            clause = ~clause
        clauses.append(clause)
    return clauses


def property_filter_text_clauses(
    filters: Sequence[PropertyFilter],
    *,
    definitions_by_name: Mapping[str, PropertyDefinition],
    operation: AccessOperation = "read",
    entity_alias: str = "entity_row",
    preserve_entity_scope: bool = False,
    set_based_entity_ids_param: str | None = None,
    operation_entity_cte: str | None = None,
) -> tuple[list[str], dict[str, Any]]:
    """EXISTS fragments + bind params for raw-SQL entity queries.

    The enclosing statement must already bind ``:project_id`` and
    ``:tenant_id`` (the read-model queries do). Every user value is a bind
    param; only the validated entity alias, fixed alias indexes and
    whitelisted typed column names are interpolated into the SQL text.

    Row-level security withholds every value row of a record whose protected
    value the caller may not read, so row membership cannot reveal it. A
    non-read ``operation`` (or a public read) additionally never matches a
    property that operation may not use.

    ``preserve_entity_scope`` retains per-entity indexed probes for related
    directories. Without the planner boundary, PostgreSQL can scan matching
    values across unrelated entity types before applying the endpoint scope.
    Ordinary property queries retain their existing index-first planner choice.

    ``set_based_entity_ids_param`` names a bound UUID-array parameter for a
    large explicit entity scope. Each filter then scans its matching property
    rows once and returns their entity ids, instead of probing the sidecar once
    per entity. It is mutually exclusive with ``preserve_entity_scope``.

    ``operation_entity_cte`` names an already RLS-filtered, bounded cohort.
    Using it for the operation check avoids scanning the entire project for
    every correlated property probe.

    """

    validate_identifier(entity_alias, "entity alias")
    if set_based_entity_ids_param is not None:
        validate_identifier(set_based_entity_ids_param, "bind parameter")
    if operation_entity_cte is not None:
        validate_identifier(operation_entity_cte, "operation entity scope")
    if preserve_entity_scope and set_based_entity_ids_param is not None:
        raise ValueError(
            "preserve_entity_scope and set_based_entity_ids_param are mutually exclusive"
        )
    fragments: list[str] = []
    params: dict[str, Any] = {}
    for index, property_filter in enumerate(filters):
        resolved = _resolve_filter(property_filter, definitions_by_name)
        alias = f"property_value_{index}"
        filter_entity_alias = (
            f"property_filter_entity_{index}"
            if set_based_entity_ids_param is not None
            else entity_alias
        )
        key_param = f"property_filter_{index}_key"
        params[key_param] = resolved.key
        predicate = ""
        if resolved.column is not None and (
            preserve_entity_scope or set_based_entity_ids_param is not None
        ):
            predicate, value_params = scoped_property_value_predicate(
                alias=alias,
                column=resolved.column,
                operator=resolved.op,
                values=resolved.values,
                parameter=f"property_filter_{index}_scoped_value",
            )
            params.update(value_params)
        elif resolved.column is not None:
            values_param = f"property_filter_{index}_values"
            operator_param = f"property_filter_{index}_operator"
            column_param = f"property_filter_{index}_column"
            params[values_param] = json.dumps(resolved.values, default=str, allow_nan=False)
            params[operator_param] = resolved.op
            params[column_param] = resolved.column
            target_scope = (
                f", 'entity', CAST(:{set_based_entity_ids_param} AS uuid[])"
                if set_based_entity_ids_param is not None
                else f", 'entity', ARRAY[{entity_alias}.id]::uuid[]"
                if preserve_entity_scope
                else ""
            )
            predicate = (
                f"AND {alias}.id IN (SELECT lodge_property_value_candidate_ids("
                f":project_id, :{key_param}, :{column_param}, :{operator_param}, "
                f"CAST(:{values_param} AS jsonb){target_scope}))"
            )
        negated = property_filter.op in NEGATED_PROPERTY_FILTER_OPS
        candidates = (
            f"SELECT operation_candidate.id FROM {operation_entity_cte} operation_candidate "
            "WHERE operation_candidate.project_id = :project_id"
            if operation_entity_cte is not None
            else PROJECT_ENTITY_IDS_SQL
        )
        guard, guard_params = operation_admitted_sql(
            kind=AssetKind.ENTITY,
            id_sql=f"{filter_entity_alias}.id",
            candidate_ids_sql=candidates,
            operation=operation,
            prefix=f"property_filter_{index}_operation",
            property_param=key_param,
        )
        params.update(guard_params)
        branch_guard, branch_params = visible_property_sql(alias)
        params.update(branch_params)
        if set_based_entity_ids_param is not None:
            matches_alias = f"property_filter_matches_{index}"
            fragments.append(
                set_based_property_filter_sql(
                    entity_alias=entity_alias,
                    filter_entity_alias=filter_entity_alias,
                    property_alias=alias,
                    matches_alias=matches_alias,
                    entity_ids_param=set_based_entity_ids_param,
                    key_param=key_param,
                    branch_guard=branch_guard,
                    predicate=predicate,
                    operation_guard=guard,
                    negated=negated,
                )
            )
            continue
        prefix = "NOT EXISTS" if negated else "EXISTS"
        # The project check is opaque (IS NOT FALSE) so it cannot become an
        # index condition; see build_property_filter_clause.
        fragments.append(
            f"""{prefix} (
                SELECT 1
                FROM ontology_property_values {alias}
                WHERE {alias}.entity_id = {entity_alias}.id
                  AND {branch_guard}
                  AND ({alias}.project_id = {entity_alias}.project_id) IS NOT FALSE
                  AND ({alias}.tenant_id IS NULL
                       OR {alias}.tenant_id = :tenant_id)
                  AND {alias}.property_name = :{key_param}
                  AND {guard}
                  {predicate}
                  {"OFFSET 0" if preserve_entity_scope else ""}
            )"""
        )
    return fragments, params


__all__ = [
    "MAX_PROPERTY_FILTERS",
    "SHORT_TEXT_INDEX_BYTES",
    "PropertyFilter",
    "TYPED_SIDECAR_COLUMNS",
    "NEGATED_PROPERTY_FILTER_OPS",
    "PROJECT_ENTITY_IDS_SQL",
    "PROJECT_RELATIONSHIP_IDS_SQL",
    "VALID_PROPERTY_FILTER_OPS",
    "build_property_filter_clause",
    "parse_property_filters",
    "property_filter_text_clauses",
    "text_property_match_clause",
]
