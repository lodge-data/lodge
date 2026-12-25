"""Source columns for the name-rendering branch actually selected by a row."""

from __future__ import annotations

from typing import Any

from backend.modules.ontology.tabular_mapping.common import (
    _NAME_TEMPLATE_TOKEN_RE,
    MappingValidation,
)

# PostgreSQL btrim must match Python str.strip for template blank detection.
NAME_WHITESPACE = "".join(map(chr, (
    *range(9, 14), *range(28, 33), 133, 160, 5760, *range(8192, 8203),
    8232, 8233, 8239, 8287, 12288,
)))


def template_has_literal(validation: MappingValidation) -> bool:
    return bool(_NAME_TEMPLATE_TOKEN_RE.sub("", validation.name_template or "").strip())


def canonical_name_source_columns(
    validation: MappingValidation, row: dict[str, Any]
) -> list[str]:
    if validation.name_template and (
        template_has_literal(validation)
        or any(
            row.get(column) is not None and str(row[column]).strip()
            for column in validation.name_template_tokens
        )
    ):
        return list(validation.name_template_tokens)
    if validation.name_column and row.get(validation.name_column) not in (None, ""):
        return [validation.name_column]
    return list(validation.identity_columns)


# Evaluated only for the canonical-name spec, against the same durable source
# JSON used by the other property specs. Values stay bound parameters.
CANONICAL_NAME_SOURCE_COLUMNS_SQL = """
CASE
  WHEN :name_has_template AND (
    :name_template_literal OR EXISTS (
      SELECT 1
      FROM jsonb_array_elements_text(CAST(:name_template_tokens AS jsonb)) token(column_name)
      WHERE btrim(r.source_json ->> token.column_name, :name_whitespace) <> ''
    )
  ) THEN CAST(:name_template_tokens AS jsonb)
  WHEN r.source_json ->> CAST(:name_column AS text) <> ''
    THEN jsonb_build_array(CAST(:name_column AS text))
  ELSE CAST(:name_identity_columns AS jsonb)
END
"""
