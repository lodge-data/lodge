"""Prompt rendering for the LLM ontology proposer."""

from __future__ import annotations

import json
from typing import Any

from backend.core.tables.storage.tiered_read import TieredReadResult
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyProfile

_MAX_COLUMNS = 60
_MAX_CELL_CHARS = 120


def _build_prompt(
    *,
    datatable: DataTable,
    profile: TabularOntologyProfile,
    sample: TieredReadResult,
    existing_entity_types: list[str],
    sample_row_limit: int,
) -> str:
    """Render the proposal request as a single user message."""
    columns = profile.column_profiles[:_MAX_COLUMNS]
    columns_block = "\n".join(
        f"- {col.get('name')}: type={col.get('property_type') or 'unknown'}, "
        f"distinct_rate={col.get('distinct_rate')}, null_rate={col.get('null_rate')}"
        for col in columns
    )
    sample_rows = sample.rows[:sample_row_limit]
    sample_block = json.dumps([_truncate_row(row) for row in sample_rows], default=str, indent=2)
    existing_block = (
        ", ".join(sorted(existing_entity_types)) if existing_entity_types else "(none yet)"
    )

    return _PROMPT_TEMPLATE.format(
        display_name=datatable.display_name or "(unnamed)",
        row_count=profile.row_count,
        columns_block=columns_block,
        sample_block=sample_block,
        existing_block=existing_block,
    )


def _truncate_row(row: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in row.items():
        if isinstance(value, str) and len(value) > _MAX_CELL_CHARS:
            out[key] = value[: _MAX_CELL_CHARS - 1] + "…"
        else:
            out[key] = value
    return out


_PROMPT_TEMPLATE = """\
You are proposing a tabular-ontology mapping for the table below. \
Each row of this table will become one entity in a knowledge graph.

Table: {display_name}
Approximate rows: {row_count}

Columns:
{columns_block}

Sample rows (JSON):
{sample_block}

Tenant already has these entity types defined: {existing_block}

Decide:
1. ``entity_type``: a short snake_case name for what each row represents. \
Prefer reusing one of the existing entity types if it semantically fits; \
otherwise propose a new one. For time-series / observation tables \
("bitcoin price every minute"), use a name that matches the row -- \
e.g. ``crypto_price_observation`` -- not the broader subject \
("bitcoin").
2. ``identity_columns``: the columns that uniquely identify a row. \
Composite keys are fine (e.g. ``["coin_id", "timestamp"]`` for a \
price-observation table).
3. ``name_column``: the column whose value is the best human label \
for an entity in a UI list. Must NOT be a timestamp/datetime column \
(those produce useless entity labels). If no good string column \
exists, return null.
4. ``property_mappings``: every non-identity, non-name, non-Lodge-metadata \
column should become a property. Skip Lodge-generated bookkeeping columns \
such as ``_lodge_*``, ``__lodge_*``, ``lodge_document_*``, ``row_id*``, \
``agent_status``, ``agent_error``, ``agent_model``, \
``agent_prompt_hash``, ``agent_response_json``, \
``lodge_provider_evidence_refs``, and ``lodge_managed_cell_fingerprints``. \
Use snake_case for the property name. ``type`` must be one of: string, \
number, boolean, datetime, date, json.
5. ``display_name``: a Title Case human label for the entity_type.

Output strict JSON matching this exact shape, with no surrounding \
text or markdown fences:

{{
  "entity_type": string,
  "display_name": string,
  "identity_columns": string[],
  "name_column": string | null,
  "property_mappings": [
    {{ "property": string, "column": string, "type": string }}
  ],
  "relationship_mappings": []
}}
"""
