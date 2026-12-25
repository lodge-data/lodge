"""Choose stable identity and name columns for a tabular mapping."""

from __future__ import annotations

from typing import Any

from backend.core.tables.ingestion.core import INTERNAL_ROW_ID_COLUMN
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyProfile
from backend.modules.ontology.tabular_mapping.common import (
    TabularOntologyError,
    _ontology_source_column_names,
    _slug,
    is_headerless_export_column,
    is_synthetic_identity_column,
)


def _choose_identity(profile: TabularOntologyProfile, datatable: DataTable) -> list[str]:
    source_column_names = _ontology_source_column_names(datatable)
    source_columns = set(source_column_names)

    def _usable(column: str) -> bool:
        return column in source_columns and not is_headerless_export_column(column)

    if datatable.pk_columns:
        pk = [c for c in datatable.pk_columns if _usable(c)]
        if pk:
            return pk
    if profile.candidate_keys:
        cols = profile.candidate_keys[0].get("columns")
        if isinstance(cols, list) and all(isinstance(c, str) for c in cols):
            filtered = [c for c in cols if _usable(c)]
            if filtered:
                return filtered
    for column in source_column_names:
        if column.lower() in {"id", f"{_slug(datatable.display_name)}_id"}:
            return [column]
    if not profile.column_profiles:
        raise TabularOntologyError(
            "Cannot propose an ontology mapping for a table with no columns."
        )
    ranked = sorted(
        (
            p
            for p in profile.column_profiles
            if not is_headerless_export_column(str(p.get("name") or ""))
        ),
        key=lambda p: float(p.get("distinct_rate") or 0),
        reverse=True,
    )
    if ranked:
        return [str(ranked[0]["name"])]
    # Every column is a header-less export artifact (a row index, not
    # data). The table still maps: key rows by the stable internal row
    # id the ingestion layer stamps on every row.
    return [INTERNAL_ROW_ID_COLUMN]


# Column-name patterns that are *almost certainly* not useful as a
# display name even if they're typed as ``string`` -- timestamp / date
# columns end up here when a connector ingests ISO strings before the
# profiler narrows them. Picking ``datetime`` or ``timestamp`` as the
# entity name yields entities labelled "2026-05-08T17:00:00Z", which
# is useless for browsing. Operators can override post-proposal; this
# just keeps the default sane.
_TIMESTAMP_NAME_TOKENS: frozenset[str] = frozenset(
    {
        "datetime",
        "timestamp",
        "ts",
        "time",
        "date",
        "created_at",
        "updated_at",
        "captured_at",
        "emitted_at",
        "completed_at",
        "started_at",
        "synced_at",
    }
)


def _looks_like_timestamp(profile_entry: dict[str, Any]) -> bool:
    """Reject timestamp-shaped string columns from the name-column
    fallback. Checks both the column name and the profiler's typed
    classification: a column named ``datetime`` typed as ``string`` is
    still a timestamp; ditto for ``property_type='datetime'`` columns."""
    raw_name = str(profile_entry.get("name") or "")
    lower = raw_name.lower()
    if lower in _TIMESTAMP_NAME_TOKENS:
        return True
    if lower.endswith("_at") or lower.endswith("_ts"):
        return True
    prop_type = str(profile_entry.get("property_type") or "")
    if prop_type in {"datetime", "date", "timestamp"}:
        return True
    return False


def _choose_name_column(profile: TabularOntologyProfile, identity_columns: list[str]) -> str | None:
    names = [str(p["name"]) for p in profile.column_profiles]
    preferred = ("name", "title", "display_name", "label", "full_name")
    for candidate in preferred:
        if candidate in names and candidate not in identity_columns:
            return candidate
    for name in names:
        lower = name.lower()
        if lower.endswith("_name") and name not in identity_columns:
            return name
    for p in profile.column_profiles:
        if (
            p.get("property_type") == "string"
            and p["name"] not in identity_columns
            and not _looks_like_timestamp(p)
        ):
            return str(p["name"])
    fallback = identity_columns[0] if identity_columns else None
    if fallback is None or is_synthetic_identity_column(fallback):
        # A synthetic row identity makes a useless display name; leave
        # the name unset so rendering falls through to its defaults.
        return None
    return fallback
