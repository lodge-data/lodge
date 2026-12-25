"""Shared contracts and pure helpers for tabular ontology mappings."""

from __future__ import annotations

import math
import re
import uuid
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from functools import cached_property
from typing import TYPE_CHECKING, Any, Protocol

from sqlmodel import col

from backend.core.tables.storage.row_scan import NormalizedEqualityPredicate
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.assets import AssetKind
from backend.modules.ontology.tabular_mapping import identifier_relationships
from backend.modules.ontology.tabular_mapping.schema_identity import (
    _json_hash as _json_hash,
)
from backend.modules.ontology.tabular_mapping.schema_identity import (
    schema_fingerprint as schema_fingerprint,
)

if TYPE_CHECKING:
    from backend.modules.ontology.tabular_mapping.materialization.join_targets import (
        JoinTargetCursor,
    )

TABULAR_ONTOLOGY_MATERIALIZATION_KIND = AssetKind.TABULAR_ONTOLOGY_MAPPING.value

_NAME_RE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
_TEXT_TYPES = ("CHAR", "TEXT", "VARCHAR", "STRING")
_NUMBER_TYPES = ("INT", "NUMERIC", "DECIMAL", "DOUBLE", "REAL", "FLOAT")
_DATE_TYPES = ("DATE", "TIME")
_NATIVE_SOURCE_TYPES = frozenset(
    (
        "DOUBLE PRECISION",
        *"BOOL BOOLEAN DOUBLE FLOAT FLOAT4 FLOAT8 INT INT2 INT4 INT8 INTEGER BIGINT "
        "REAL SMALLINT TEXT STRING VARCHAR CHAR BLOB BYTEA".split(),
    )
)
_ONTOLOGY_CONTRACT_MODE_CONTEXT_KEY = "ontology_contract_mode"
_ONTOLOGY_CONTRACT_MODE_ENTITIES_ONLY = "entities_only"


class TabularOntologyError(ValueError):
    """Raised for invalid tabular ontology operations."""


class MappingValidationError(TabularOntologyError):
    """Raised when a proposed mapping cannot safely be approved or run."""


ROW_RELATIONSHIP_AGGREGATIONS = frozenset({"aggregate_per_identity", "time_series"})
_INTEGRAL_TEXT_RE = re.compile(r"^-?\d+(?:\.0+)?$")


def row_filter_key(value: Any) -> Any:
    """Normalize a row_filter operand so typed and text forms of one value agree.

    Source rows arrive typed from DuckDB but may be text after a CSV or JSON
    hop, and an id lands as ``275``, ``275.0`` or ``"275"`` depending on the
    inferred column type. A filter written as ``true`` must match ``True`` and
    ``"true"``; one written as ``275`` must match ``275.0`` and ``"275"``.
    """

    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, str):
        text = value.strip()
        lowered = text.lower()
        if lowered in {"true", "false"}:
            return lowered == "true"
        if _INTEGRAL_TEXT_RE.match(text):
            return str(int(float(text)))
        return lowered
    return value


def normalized_row_filter(mapping_config: dict[str, Any] | None) -> dict[str, Any]:
    """The row_filter of a mapping config with every value in comparable form."""

    return {
        column: row_filter_key(value)
        for column, value in ((mapping_config or {}).get("row_filter") or {}).items()
    }


def mapping_lineage_key(
    mapping_config: dict[str, Any] | None,
) -> tuple[str, tuple[tuple[str, str], ...]]:
    """The entity type and row filter that make versions on one table one lineage.

    Approval keeps at most one active mapping per table under this key, and a
    new version under it supersedes the older ones.
    """

    config = mapping_config or {}
    return (
        str(config.get("entity_type") or "").strip(),
        tuple(
            sorted((column, repr(value)) for column, value in normalized_row_filter(config).items())
        ),
    )


@dataclass(frozen=True)
class MappingValidation:
    entity_type: str
    identity_columns: list[str]
    name_column: str | None
    property_mappings: list[dict[str, str]]
    relationship_mappings: list[dict[str, Any]]
    semantic_fact_lifts: list[Any] = field(default_factory=list)
    aggregation: str = "row_per_entity"
    allow_blank_identity_values: bool = False
    # Optional Python str.format-style template for the entity's
    # canonical_name, e.g. "{first_name} {last_name}" or
    # "{position}: {origin_name}". Validator pins all referenced
    # tokens to actual DataTable columns. Resolved at materialization
    # time per row; takes precedence over name_column when present.
    name_template: str | None = None
    # Pre-extracted column tokens from name_template. Stored on the
    # validation so the materializer hot loop reads them per row
    # without re-scanning the template string each time. Always set
    # in lockstep with name_template (validator owns both fields).
    name_template_tokens: tuple[str, ...] = ()
    # Required when aggregation == "latest_per_identity": the column
    # the dedup pass orders by (descending) to pick the latest row
    # per identity tuple. Validator rejects mappings that ask for
    # latest_per_identity without it -- there's no sensible default
    # ("input order" depends on read tier and would silently change
    # results when Parquet vs Postgres serves the read).
    latest_recency_column: str | None = None
    # Required when aggregation == "time_series": list of
    # {property, timestamp_column, value_column, value_type}. Definitions
    # are pinned once per mapping configuration; each materialized entity
    # writes one normalized source bucket that readers expand at query time.
    time_series_properties: list[dict[str, str]] = field(default_factory=list)
    # ``property`` preserves per-property provenance rows. ``row``
    # relies on EntityTabularContribution rows as source evidence,
    # avoiding N-properties-per-row amplification for fact tables.
    property_provenance_mode: str = "property"
    # Effective profile consolidation contract. Every large aggregation mode
    # defaults to deferred unless explicitly configured inline.
    profile_consolidation_mode: str = "inline"
    #: Column -> value equality constraints. Only matching source rows reach
    #: this mapping, and the same constraints are written into every
    #: time-series pointer ref so readers select the same rows. This is how
    #: one table with two rows per identity and date (offense and defense
    #: lines of a team-game) becomes two mappings onto one entity.
    row_filter: dict[str, Any] = field(default_factory=dict)
    #: Property name -> the type check its mapped column's cells go through
    #: (``materialization.property_checks``); text properties have none.
    property_checks: dict[str, Any] = field(default_factory=dict)

    def row_matches(self, row: dict[str, Any]) -> bool:
        return all(predicate(row.get(column)) for column, predicate in self.row_predicates.items())

    @cached_property
    def row_predicates(self) -> dict[str, Callable[[Any], bool]]:
        """``row_filter`` as per-column predicates the source scan can apply.

        One predicate per filter column, closed over the normalized filter
        operand, so the scan and :meth:`row_matches` are the same comparison.
        """

        return {
            column: NormalizedEqualityPredicate(
                expected=row_filter_key(value),
                normalize=row_filter_key,
            )
            for column, value in self.row_filter.items()
        }

    @cached_property
    def time_series_timestamp_column(self) -> str | None:
        """The one timestamp column a time-series mapping's observations share.

        Every time-series property may bind its own timestamp column; a row
        has a single observation date only when all of them agree.
        """

        if self.aggregation != "time_series":
            return None
        columns = {str(spec["timestamp_column"]) for spec in self.time_series_properties or ()}
        return columns.pop() if len(columns) == 1 else None

    @cached_property
    def time_series_property_names(self) -> frozenset[str]:
        """Names of the latest-value shadows a time-series mapping keeps."""

        return frozenset(str(spec["property"]) for spec in self.time_series_properties or ())

    @property
    def relationships_from_every_source_row(self) -> bool:
        """Whether relationships are facts of every source row.

        These aggregations keep one entity per identity, but a row is one
        observation (a player in one game) and the targets it names are the
        entity's relationships, so the projection walks the full source.
        """

        return self.aggregation in ROW_RELATIONSHIP_AGGREGATIONS


@dataclass
class _EntityEndpointRef:
    id: uuid.UUID
    project_id: uuid.UUID
    tenant_id: uuid.UUID | None
    entity_type: str | None = None


class _DirectTargetLookup(Protocol):
    def get(self, identity: tuple[Any, ...], default: Any = None) -> _EntityEndpointRef | None: ...


@dataclass
class _ResolvedRelationshipMapping:
    relationship: dict[str, Any]
    target_mapping: TabularOntologyMapping | None  # None: by identifier (identifier_relationships)
    target_entities_by_row_key: dict[str, _EntityEndpointRef]
    # A tuple-keyed dict for small direct dimensions, a write-window lookup for large ones.
    direct_target_entities_by_identity: _DirectTargetLookup | None = None
    # Join-table targets are paged from DuckDB in source-row order.
    join_targets: JoinTargetCursor | None = None
    target_identity_types: dict[str, str] = field(default_factory=dict)
    foreign_unresolved_reason: str | None = None  # set for another project: foreign_target_access


def _direct_target_identity(
    rel: dict[str, Any],
    row: dict[str, Any],
    values: tuple[Any, ...] | None = None,
) -> dict[str, Any]:
    """The direct-FK form's target identity, read from the source row's own columns.

    The single definition of this mapping: the resolver pre-pass, the row
    loop, and the existing-relationship preload all resolve targets from it
    and must agree cell for cell.

    ``values`` overrides what the row's columns say, for the one caller that
    knows better: a ``json_array`` mapping names several targets from one cell,
    so reporting an unresolved one has to name the element rather than the
    whole array it came out of.
    """
    source_values = (
        tuple(row.get(source_col) for source_col in rel["source_columns"])
        if values is None
        else values
    )
    target_columns = identifier_relationships.relationship_target_columns(rel)
    return {
        target_col: _json_safe_scalar(value)
        for value, target_col in zip(source_values, target_columns)
    }


def _json_safe(value: Any) -> Any:
    # Scalar fast path: the overwhelming majority of tabular cells are plain
    # strings/ints/bools, and this function runs once per cell per row.
    # (floats stay on the slow path for the finiteness check.)
    value_type = type(value)
    if value_type is str or value is None or value_type is int or value_type is bool:
        return value
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value) if value.is_finite() else None
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_json_safe(item) for item in value]
    if isinstance(value, tuple):
        return [_json_safe(item) for item in value]
    return value


def _json_safe_scalar(value: Any) -> Any:
    """Normalize the scalar values produced by the native row readers.

    Arrow/DuckDB rows overwhelmingly contain these four Python scalar types.
    Keeping that branch here lets the materializer avoid a function call and
    recursive container walk for every mapped cell while retaining the exact
    conversion rules for dates, decimals, UUIDs, and non-finite floats.
    """
    value_type = type(value)
    if value_type is str or value is None or value_type is int or value_type is bool:
        return value
    if value_type is float and math.isfinite(value):
        return value
    return _json_safe(value)


def _json_safe_source_row(
    row: dict[str, Any], columns: Iterable[str], *, assume_native: bool = False
) -> dict[str, Any]:
    """Return a source-column view without copying already-native rows.

    The transaction reader has already decoded public rows into a dict of
    native scalars. Returning that dict is safe because materialization never
    mutates source rows. A copied/normalized view remains the fallback for
    archive values, dates, decimals, containers, and rows carrying extras.
    """
    column_names = tuple(columns)
    if (
        assume_native
        and len(row) == len(column_names)
        and all(column in row for column in column_names)
    ):
        return row
    if len(row) == len(column_names) and all(
        column in row
        and (
            row[column] is None
            or type(row[column]) is str
            or type(row[column]) is int
            or type(row[column]) is bool
            or (type(row[column]) is float and math.isfinite(row[column]))
        )
        for column in column_names
    ):
        return row
    return {column: _json_safe(row.get(column)) for column in column_names}


def _native_source_row_types(datatable: DataTable) -> bool:
    """Whether the persisted schema decodes source cells as native scalars."""
    columns = datatable.columns or []
    return bool(columns) and all(
        str(column.get("type", "")).upper() in _NATIVE_SOURCE_TYPES for column in columns
    )


def _json_safe_columns(row: Mapping[str, Any], columns: Iterable[str]) -> tuple[Any, ...]:
    """Read a lookup tuple with a native-scalar fast path."""
    values = tuple(row.get(column) for column in columns)
    if all(
        value is None
        or type(value) is str
        or type(value) is int
        or type(value) is bool
        or (type(value) is float and math.isfinite(value))
        for value in values
    ):
        return values
    return tuple(_json_safe(value) for value in values)


def _entity_output_properties(
    properties: dict[str, Any] | None,
    *,
    derived: Iterable[str] = (),
) -> list[str]:
    """The properties a tabular contribution writes as its own scalar facts.

    ``derived`` names are excluded: a time-series mapping keeps one scalar
    shadow per time-series property on the entity for facets and filters,
    but those values are derived from the observation refs, which carry
    their own provenance. Listing 678 shadows would also overflow the
    projection contract's output locator, which is bounded by design.
    """

    skip = set(derived)
    names = {"canonical_name"}
    for key in (properties or {}).keys():
        text = str(key).strip()
        if text and text not in skip:
            names.add(text)
    return sorted(names)


def mapped_property_names(mapping_config: dict[str, Any] | None) -> list[str]:
    """The scalar property names a mapping's own config declares it writes.

    Reads ``property_mappings`` (``[{"property": ..., "column": ...}, ...]``)
    and ``time_series_properties`` (``[{"property": ..., ...}, ...]``, the
    latest-value shadow kept on the entity for facets/filters -- see
    ``MappingValidation.time_series_property_names``) directly off the raw
    config dict, without the DB-backed validation
    ``validate_tabular_ontology_mapping`` performs: this is read after a
    property-index run has already completed against an already-approved
    mapping, to scope which cached facet rows a completion should mark
    dirty (see ``facet_summary.mark_project_properties_facet_summary_dirty``)
    -- a narrower, purely-descriptive read, not a re-validation.
    """

    config = mapping_config or {}
    names: set[str] = set()
    for spec in config.get("property_mappings") or ():
        if isinstance(spec, dict):
            name = spec.get("property")
            if isinstance(name, str) and name:
                names.add(name)
    for spec in config.get("time_series_properties") or ():
        if isinstance(spec, dict):
            name = spec.get("property")
            if isinstance(name, str) and name:
                names.add(name)
    return sorted(names)


def _slug(value: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", value.lower()).strip("_")
    slug = re.sub(r"_+", "_", slug)
    if not slug or not slug[0].isalpha():
        slug = f"object_{slug}" if slug else "object"
    if slug.endswith("ies") and len(slug) > 4:
        slug = f"{slug[:-3]}y"
    elif slug.endswith("s") and not slug.endswith("ss") and len(slug) > 3:
        slug = slug[:-1]
    return slug[:64]


def _display_name(value: str) -> str:
    return re.sub(r"\s+", " ", value.replace("_", " ")).strip().title() or "Object"


def _property_slug(value: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", value.lower()).strip("_")
    slug = re.sub(r"_+", "_", slug)
    if not slug or not slug[0].isalpha():
        slug = f"property_{slug}" if slug else "property"
    return slug[:64]


def _column_names(datatable: DataTable) -> list[str]:
    return [
        str(c.get("name"))
        for c in datatable.columns or []
        if isinstance(c, dict) and isinstance(c.get("name"), str)
    ]


def _ontology_source_column_names(datatable: DataTable) -> list[str]:
    return [name for name in _column_names(datatable) if not _is_lodge_metadata_column(name)]


def _is_lodge_metadata_column(column_name: str) -> bool:
    from backend.core.tables.ingestion.core import is_internal_column

    normalized = _strip_generated_column_suffix(column_name.strip())
    if is_internal_column(column_name) or is_internal_column(normalized):
        return True
    if normalized == "row_id":
        return True
    if normalized.startswith("_lodge_") or normalized.startswith("__lodge_"):
        return True
    if normalized.startswith("lodge_document_"):
        return True
    return normalized in {
        "agent_error",
        "agent_model",
        "agent_prompt_hash",
        "agent_response_json",
        "agent_status",
        "lodge_managed_cell_fingerprints",
        "lodge_provider_evidence_refs",
    }


_HEADERLESS_EXPORT_COLUMN_RE = re.compile(r"^unnamed(?:_\d+)?$")


def is_headerless_export_column(name: str) -> bool:
    """True for ``unnamed`` / ``unnamed_N`` columns.

    Spreadsheet exports that carry a row-index column without a header
    surface under these auto-generated names. They are always synthetic
    row positions, never real-world identity, so identity selection and
    identifier-claim inference must skip them.
    """
    return bool(_HEADERLESS_EXPORT_COLUMN_RE.match(name.strip().lower()))


def is_synthetic_identity_column(name: str) -> bool:
    """True when a column keys rows without describing real-world identity.

    Covers the ingestion-internal row id (used to map genuinely ID-less
    tables) and header-less export columns. Neither may ever become an
    identifier claim or an entity display name.
    """
    from backend.core.tables.ingestion.core import INTERNAL_ROW_ID_COLUMN

    return name == INTERNAL_ROW_ID_COLUMN or is_headerless_export_column(name)


def _strip_generated_column_suffix(column_name: str) -> str:
    normalized = column_name
    while re.search(r"_(?:x|y|\d+)$", normalized):
        normalized = re.sub(r"_(?:x|y|\d+)$", "", normalized)
    return normalized


#: The two ways a materialization reports that its DataTable's schema is not
#: the one its mapping was certified on. Validation says the first when the
#: mapping is checked against the table; the run's source snapshot says the
#: second when the pinned fingerprint no longer reproduces. The freshness
#: refresh repairs a compatible drift only when it recognises the failure, so
#: both spellings live here where every reader of them can see both.
STALE_SCHEMA_ERRORS: tuple[str, ...] = (
    "Mapping was built for a different DataTable schema",
    "Pinned materialization source schema no longer matches the run",
)


def _tenant_filter(stmt, model, tenant_id: uuid.UUID | None):
    if tenant_id is None:
        return stmt.where(col(model.tenant_id).is_(None))
    return stmt.where(col(model.tenant_id) == tenant_id)


def _ensure_same_tabular_scope(
    *,
    source_project_id: uuid.UUID,
    source_tenant_id: uuid.UUID | None,
    target_project_id: uuid.UUID,
    target_tenant_id: uuid.UUID | None,
    label: str,
) -> None:
    if target_project_id != source_project_id or target_tenant_id != source_tenant_id:
        raise MappingValidationError(
            f"{label} belongs to a different project or tenant than the source DataTable."
        )


def _identity_resolution_config_from_template(
    template: dict[str, Any],
    source_column_set: set[str],
) -> dict[str, Any]:
    raw = template.get("identity_resolution")
    if not isinstance(raw, dict):
        return {}
    config = {key: value for key, value in raw.items() if key != "identifier_claims"}
    claims = [
        dict(claim)
        for claim in raw.get("identifier_claims") or []
        if isinstance(claim, dict) and claim.get("column") in source_column_set
    ]
    if claims:
        config["identifier_claims"] = claims
    return config


# Reject format specs and attribute access that could bypass column validation.
_NAME_TEMPLATE_TOKEN_RE = re.compile(r"\{([a-zA-Z_][a-zA-Z0-9_]*)\}")
