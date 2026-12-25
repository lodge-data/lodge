"""Field-level validators for tabular ontology mapping configs."""

from __future__ import annotations

import re
from typing import Any

from backend.core.security.sql_safety import validate_identifier
from backend.core.tables.ingestion.column_schema import sanitize_column_name
from backend.core.tables.ingestion.core import INTERNAL_ROW_ID_COLUMN
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    NUMERIC_TIME_SERIES_SHADOWS,
    TIME_SERIES_SHADOWS,
    TIME_SERIES_VALUE_TYPES,
)
from backend.modules.ontology.tabular_mapping.common import (
    _NAME_TEMPLATE_TOKEN_RE,
    MappingValidationError,
    _column_names,
    _is_lodge_metadata_column,
    _ontology_source_column_names,
)

_VALID_AGGREGATIONS = frozenset(
    {"row_per_entity", "latest_per_identity", "time_series", "aggregate_per_identity"}
)
_VALID_PROPERTY_PROVENANCE_MODES = frozenset({"property", "row"})
_VALID_PROFILE_CONSOLIDATION_MODES = frozenset({"inline", "deferred"})
MISSING_SOURCE_ROW_POLICY_ARCHIVE = "archive"
MISSING_SOURCE_ROW_POLICY_KEEP = "keep"
_VALID_MISSING_SOURCE_ROW_POLICIES = frozenset(
    {MISSING_SOURCE_ROW_POLICY_ARCHIVE, MISSING_SOURCE_ROW_POLICY_KEEP}
)
_DEFAULT_AGGREGATION = "row_per_entity"


def normalize_aggregation(mapping_config: dict[str, Any]) -> str:
    """Return a validated ``aggregation`` value or raise.

    Public helper because both the validator and the materializer
    need the same canonical lookup. Treating an unknown value
    as the default would silently downgrade a typo'd time_series
    mapping to row_per_entity -- safer to refuse and surface the typo.
    """
    raw = mapping_config.get("aggregation")
    if raw is None:
        return _DEFAULT_AGGREGATION
    if raw not in _VALID_AGGREGATIONS:
        raise MappingValidationError(
            f"aggregation {raw!r} is not one of {sorted(_VALID_AGGREGATIONS)}."
        )
    return raw


def normalize_property_provenance_mode(
    mapping_config: dict[str, Any],
    *,
    row_by_default: bool = False,
) -> str:
    raw = mapping_config.get("property_provenance_mode")
    if raw is None:
        if row_by_default:
            return "row"
        return "property"
    if raw not in _VALID_PROPERTY_PROVENANCE_MODES:
        raise MappingValidationError(
            "property_provenance_mode "
            f"{raw!r} is not one of {sorted(_VALID_PROPERTY_PROVENANCE_MODES)}."
        )
    return raw


def normalize_profile_consolidation_mode(
    mapping_config: dict[str, Any],
    *,
    defer_by_default: bool = False,
) -> str:
    raw = mapping_config.get("profile_consolidation_mode")
    if raw is not None:
        if not isinstance(raw, str):
            raise MappingValidationError("profile_consolidation_mode must be a string.")
        value = raw.strip().lower()
        if value not in _VALID_PROFILE_CONSOLIDATION_MODES:
            raise MappingValidationError(
                "profile_consolidation_mode "
                f"{raw!r} is not one of {sorted(_VALID_PROFILE_CONSOLIDATION_MODES)}."
            )
        return value
    if defer_by_default:
        return "deferred"
    return "inline"


def normalize_missing_source_row_policy(mapping_config: dict[str, Any] | None) -> str:
    """Return ``'archive'`` (default) or ``'keep'`` for vanished source rows."""
    raw = (mapping_config or {}).get("missing_source_row_policy")
    if raw is None:
        return MISSING_SOURCE_ROW_POLICY_ARCHIVE
    if not isinstance(raw, str):
        raise MappingValidationError("missing_source_row_policy must be a string.")
    value = raw.strip().lower()
    if value not in _VALID_MISSING_SOURCE_ROW_POLICIES:
        raise MappingValidationError(
            "missing_source_row_policy "
            f"{raw!r} is not one of {sorted(_VALID_MISSING_SOURCE_ROW_POLICIES)}."
        )
    return value


def unknown_column_message(datatable: DataTable, label: str, column: object) -> str:
    """Explain a column reference that is not on ``datatable``.

    Upload stores each source header as a lowercase Postgres identifier
    (``CustID`` becomes ``custid``). Callers that know the source file
    often send the original header, so name the stored column when the
    reference is just the un-normalized header; otherwise list the
    columns the table does have.
    """
    message = f"{label} column {column!r} is not on this DataTable."
    stored = sanitize_column_name(str(column))
    if stored != column and stored in set(_column_names(datatable)):
        return f"{message} Lodge stores uploaded headers as lowercase identifiers; use {stored!r}."
    available = ", ".join(sorted(_ontology_source_column_names(datatable)))
    return f"{message} Columns on this table: {available}."


def _validate_columns(
    datatable: DataTable,
    columns: list[str],
    label: str,
    *,
    allow_source_row_id: bool = False,
) -> list[str]:
    known = set(_column_names(datatable))
    if not columns:
        raise MappingValidationError(f"{label} must include at least one column.")
    for column in columns:
        if column not in known:
            raise MappingValidationError(unknown_column_message(datatable, label, column))
        validate_identifier(column, "column name")
        if _is_lodge_metadata_column(column) and not (
            allow_source_row_id and column == INTERNAL_ROW_ID_COLUMN
        ):
            raise MappingValidationError(
                f"{label} column {column!r} is Lodge metadata; choose a source data column instead."
            )
    return columns


def _validate_time_series_properties(
    mapping_config: dict[str, Any],
    *,
    datatable: DataTable,
    aggregation: str,
    identity_columns: list[str],
    property_mappings: list[dict[str, str]],
    name_column: str | None,
) -> list[dict[str, str]]:
    """Validate ``mapping_config["time_series_properties"]`` against
    the aggregation mode.

    ``time_series`` REQUIRES a non-empty list -- the whole point of
    that aggregation mode is the time-series property model; a
    time_series mapping with no time-series properties would create
    one Entity per identity with no queryable history, which is just
    a worse latest_per_identity.

    Other aggregations must NOT carry the field. Setting time-series
    properties on a row_per_entity mapping would silently no-op (the
    materializer wouldn't know what to do with them) and mislead
    operators -- reject explicitly.

    Each entry shape:
        {
            "property": "<snake_case property name>",
            "timestamp_column": "<column on the source DataTable>",
            "value_column": "<column on the source DataTable>",
            "value_type": "number" | "string" | "boolean" | "datetime",
        }

    Validation rules:
    - timestamp_column and value_column must exist on the DataTable.
    - timestamp_column cannot be value_column.
    - timestamp_column / value_column cannot be in identity_columns
      (identity defines the bucket; the TS columns are *within* it).
    - value_column cannot also be in property_mappings or
      name_column -- the materializer would store it twice.
    - value_type must be one of the allowed enum.
    - property names must be unique across the list AND must not
      collide with any property in property_mappings (an entity's
      properties live in one namespace).
    """
    raw = mapping_config.get("time_series_properties")
    if aggregation != "time_series":
        if raw is not None and raw != []:
            raise MappingValidationError(
                "time_series_properties is only valid when aggregation is "
                f"'time_series'; got aggregation {aggregation!r}."
            )
        return []
    # aggregation == "time_series"
    if not isinstance(raw, list) or not raw:
        raise MappingValidationError(
            "time_series aggregation requires time_series_properties to be a "
            "non-empty list of {property, timestamp_column, value_column, value_type}."
        )
    column_names = set(_column_names(datatable))
    static_property_names = {item["property"] for item in property_mappings}
    seen: list[dict[str, str]] = []
    seen_names: set[str] = set()
    for idx, entry in enumerate(raw):
        if not isinstance(entry, dict):
            raise MappingValidationError(
                f"time_series_properties[{idx}] must be an object; got {type(entry).__name__}."
            )
        property_name = str(entry.get("property") or "").strip()
        ts_col = str(entry.get("timestamp_column") or "").strip()
        val_col = str(entry.get("value_column") or "").strip()
        val_type = str(entry.get("value_type") or "").strip()
        if not property_name:
            raise MappingValidationError(f"time_series_properties[{idx}].property is required.")
        if property_name in seen_names:
            raise MappingValidationError(
                f"time_series_properties[{idx}].property {property_name!r} is duplicated."
            )
        if property_name in static_property_names:
            raise MappingValidationError(
                f"time_series_properties[{idx}].property {property_name!r} also appears in "
                "property_mappings; an entity's properties share one namespace."
            )
        for key, column in (("timestamp_column", ts_col), ("value_column", val_col)):
            if column not in column_names:
                raise MappingValidationError(
                    unknown_column_message(
                        datatable, f"time_series_properties[{idx}].{key}", column
                    )
                )
        if _is_lodge_metadata_column(ts_col):
            raise MappingValidationError(
                f"time_series_properties[{idx}].timestamp_column {ts_col!r} is Lodge metadata; "
                "choose a source data column instead."
            )
        if _is_lodge_metadata_column(val_col):
            raise MappingValidationError(
                f"time_series_properties[{idx}].value_column {val_col!r} is Lodge metadata; "
                "choose a source data column instead."
            )
        if ts_col == val_col and val_type != "datetime":
            # A datetime series over its own timestamp column is the one
            # legitimate overlap: its latest shadow is "when was this last
            # observed", which a group of hourly readings has no other way
            # to carry onto the entity.
            raise MappingValidationError(
                f"time_series_properties[{idx}].timestamp_column and value_column "
                "cannot be the same column unless value_type is 'datetime'."
            )
        if ts_col in identity_columns or val_col in identity_columns:
            raise MappingValidationError(
                f"time_series_properties[{idx}] cannot use a column that's also in "
                "identity_columns; identity defines the bucket, the time-series "
                "columns are within it."
            )
        if val_col in {item["column"] for item in property_mappings}:
            raise MappingValidationError(
                f"time_series_properties[{idx}].value_column {val_col!r} is also a "
                "static property_mapping; pick one or the other."
            )
        if name_column is not None and val_col == name_column:
            raise MappingValidationError(
                f"time_series_properties[{idx}].value_column {val_col!r} is also "
                "name_column; pick one or the other."
            )
        if val_type not in TIME_SERIES_VALUE_TYPES:
            raise MappingValidationError(
                f"time_series_properties[{idx}].value_type {val_type!r} not in "
                f"{sorted(TIME_SERIES_VALUE_TYPES)}."
            )
        shadow = str(entry.get("shadow") or "latest").strip()
        if shadow not in TIME_SERIES_SHADOWS:
            raise MappingValidationError(
                f"time_series_properties[{idx}].shadow {shadow!r} not in "
                f"{sorted(TIME_SERIES_SHADOWS)}."
            )
        if shadow in NUMERIC_TIME_SERIES_SHADOWS and val_type != "number":
            raise MappingValidationError(
                f"time_series_properties[{idx}].shadow {shadow!r} needs value_type 'number'; "
                f"got {val_type!r}."
            )
        seen.append(
            {
                "property": property_name,
                "timestamp_column": ts_col,
                "value_column": val_col,
                "value_type": val_type,
                "shadow": shadow,
            }
        )
        seen_names.add(property_name)
    return seen


def _validate_name_template(
    mapping_config: dict[str, Any],
    *,
    datatable: DataTable,
) -> str | None:
    """Validate ``mapping_config["name_template"]`` against table columns.

    Accepts a Python str.format-style template ("{first_name} {last_name}")
    and validates that every token references a real DataTable column.
    Rejects format-spec or attribute-access syntax (those would let the
    template surface attributes that aren't real columns).

    Returns the canonical template string, or ``None`` if not set.
    """
    raw = mapping_config.get("name_template")
    if raw is None:
        return None
    if not isinstance(raw, str):
        raise MappingValidationError("name_template must be a string.")
    template = raw.strip()
    if not template:
        return None
    tokens = _NAME_TEMPLATE_TOKEN_RE.findall(template)
    # Check for brace patterns the strict regex didn't match BEFORE
    # the "no tokens" check -- otherwise "{x:.2f}" silently fails the
    # latter even though the real defect is that it's a format spec
    # we don't support. Format specs ({x:.2f}) and attribute access
    # ({a.b}) bypass column validation and could surface arbitrary
    # row attributes at render time, so reject them explicitly.
    all_brace_payloads = re.findall(r"\{([^}]*)\}", template)
    bad = [t for t in all_brace_payloads if t and t not in tokens]
    if bad:
        raise MappingValidationError(
            f"name_template contains unsupported placeholder(s): {bad!r}. "
            "Only bare {column_name} tokens are allowed."
        )
    if not tokens:
        raise MappingValidationError(
            "name_template must reference at least one column via {column_name}."
        )
    _validate_columns(datatable, tokens, "name_template")
    return template


def _render_canonical_name(
    *,
    row: dict[str, Any],
    identities: dict[str, Any],
    name_template: str | None,
    name_column: str | None,
    name_template_tokens: tuple[str, ...] = (),
    name_template_parts: tuple[str, ...] = (),
) -> str:
    """Resolve an entity's canonical_name from one source row.

    Priority: name_template (rendered with row values) > name_column
    > identity values joined with ' / '. Missing template tokens fall
    back to the empty string rather than raising -- a single missing
    field shouldn't fail the whole materialization, and the validator
    already pinned all tokens to real columns at approval time. If
    the rendered template is blank (every token was empty), fall back
    further to identity values so the entity always has a usable name.
    """
    if name_template:
        if name_template_tokens:
            # Validation has already extracted and checked the tokens. Split
            # once per mapping rather than running a regex substitution per
            # row in the compiler's hot path.
            pieces = name_template_parts or _NAME_TEMPLATE_TOKEN_RE.split(name_template)
            rendered = "".join(
                piece if index % 2 == 0 else ("" if row.get(piece) is None else str(row[piece]))
                for index, piece in enumerate(pieces)
            ).strip()
        else:
            rendered = _NAME_TEMPLATE_TOKEN_RE.sub(
                lambda match: "" if row.get(match.group(1)) is None else str(row[match.group(1)]),
                name_template,
            ).strip()
        if rendered:
            return rendered
    if name_column:
        value = row.get(name_column)
        if value not in (None, ""):
            return str(value)
    return " / ".join(str(v) for v in identities.values())


def _validate_latest_recency_column(
    mapping_config: dict[str, Any],
    *,
    datatable: DataTable,
    aggregation: str,
    identity_columns: list[str],
) -> str | None:
    """Validate ``mapping_config["latest_recency_column"]`` against the
    aggregation mode.

    ``latest_per_identity`` requires a recency column so dedup is
    deterministic across read-tier choices (Parquet vs live Postgres
    can return rows in different orders; "input order wins" would
    silently change the chosen entity per row when the storage tier
    flips).

    Other aggregations must NOT carry a recency column -- it'd be a
    silent no-op that misleads operators about how the data is being
    materialized. Reject it explicitly.
    """
    raw = mapping_config.get("latest_recency_column")
    if aggregation != "latest_per_identity":
        if raw is not None:
            raise MappingValidationError(
                f"latest_recency_column is only valid when aggregation is "
                f"'latest_per_identity'; got aggregation {aggregation!r}."
            )
        return None
    # aggregation == "latest_per_identity"
    if raw is None or not isinstance(raw, str) or not raw.strip():
        raise MappingValidationError(
            "latest_per_identity requires latest_recency_column to be set "
            "to a column name (used to pick the latest row per identity tuple)."
        )
    if raw in identity_columns:
        raise MappingValidationError(
            f"latest_recency_column {raw!r} cannot also be in identity_columns; "
            "the identity tuple defines the bucket, the recency column orders within it."
        )
    _validate_columns(datatable, [raw], "latest_recency_column")
    return raw
