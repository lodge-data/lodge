"""Per-kind locator selection for ranked assets.

Token overlap picks within an asset (chunk, column, section, property,
binding); kinds with one canonical addressable surface (a network
workspace's mapping view, a spreadsheet range, a
network mapping's edge-weight column) return that surface as a constant.
"""

from __future__ import annotations

import json
from typing import Any, Mapping

from backend.modules.assets import AssetKind
from backend.modules.search.agent_search.corpus import AssetSearchDocument
from backend.modules.search.agent_search.ranking import overlap_score, tokens


def best_locator(
    doc: AssetSearchDocument,
    query_toks: tuple[str, ...],
) -> Mapping[str, Any] | None:
    """Generic per-kind locator pick (see module docstring)."""
    kind = doc.key[0]
    if kind == AssetKind.DOCUMENT.value:
        return _best_chunk_locator(doc, query_toks)
    if kind == AssetKind.DATATABLE.value:
        return _best_row_locator(doc, query_toks) or _best_column_locator(doc, query_toks)
    if kind == AssetKind.TRANSFORM.value:
        line_count = int(doc.locator_hints.get("line_count") or 1)
        return {"line_range": [1, max(line_count, 1)]}
    if kind == AssetKind.ENTITY.value:
        return _best_entity_locator(doc, query_toks)
    if kind == AssetKind.NETWORK_WORKSPACE.value:
        return {"view": "mapping"}
    if kind == AssetKind.NETWORK_MAPPING.value:
        return _network_mapping_locator(doc, query_toks)
    if kind == AssetKind.SPREADSHEET_WORKSPACE.value:
        sheet = _first_sheet_name(doc.locator_hints)
        if sheet:
            return {"sheet": sheet}
    if kind == AssetKind.PUBLISHED_DATASET.value:
        source_type = _payload_source_type(doc)
        if source_type:
            return {"payload": source_type}
    if kind in (AssetKind.DOCUMENT_WORKSPACE.value, "report"):
        sections = doc.locator_hints.get("sections")
        if isinstance(sections, list) and sections:
            best = _best_by_overlap(((str(s), str(s)) for s in sections), query_toks)
            return {"section": best or str(sections[0])}
    return None


def _best_by_overlap(
    options: Any,
    query_toks: tuple[str, ...],
) -> str | None:
    """Best (key, text) option by token overlap with the query; None on no overlap."""
    best: tuple[float, str | None] = (0.0, None)
    for key, text in options:
        score = overlap_score(query_toks, text)
        if score > best[0]:
            best = (score, key)
    return best[1]


def _network_mapping_locator(
    doc: AssetSearchDocument,
    query_toks: tuple[str, ...],
) -> Mapping[str, Any] | None:
    config_fields = doc.locator_hints.get("config_fields")
    if not isinstance(config_fields, Mapping) or not config_fields:
        return None
    best = _best_by_overlap(
        ((str(name), str(value)) for name, value in config_fields.items()), query_toks
    )
    if best:
        return {"field": best}
    # The edge weight is what makes the mapping a weighted graph — the
    # canonical addressable field when the query doesn't name a column.
    if "edge_weight_col" in config_fields:
        return {"field": "edge_weight_col"}
    return {"field": next(iter(config_fields))}


def _best_row_locator(
    doc: AssetSearchDocument,
    query_toks: tuple[str, ...],
) -> Mapping[str, Any] | None:
    """Row-level locator when the query names a row identity: an id-like
    column whose value's tokens all appear in the query."""
    rows = doc.locator_hints.get("rows")
    if not isinstance(rows, list):
        return None
    query_set = set(query_toks)
    for row in rows:
        if not isinstance(row, Mapping):
            continue
        for column, value in row.items():
            if not str(column).lower().endswith("id"):
                continue
            value_toks = tokens(str(value)) if value is not None else ()
            if value_toks and set(value_toks) <= query_set:
                return {"row": {str(column): str(value)}}
    return None


def _best_chunk_locator(
    doc: AssetSearchDocument,
    query_toks: tuple[str, ...],
) -> Mapping[str, Any] | None:
    chunks = doc.locator_hints.get("chunks")
    if not isinstance(chunks, list):
        return None
    best: tuple[float, Mapping[str, Any] | None] = (0.0, None)
    for chunk in chunks:
        if not isinstance(chunk, dict):
            continue
        score = overlap_score(query_toks, str(chunk.get("content") or ""))
        locator = chunk.get("locator")
        if score > best[0] and isinstance(locator, Mapping):
            best = (score, locator)
    return best[1]


def _best_column_locator(
    doc: AssetSearchDocument,
    query_toks: tuple[str, ...],
) -> Mapping[str, Any] | None:
    """Best column by query overlap; ties break toward the column the
    asset's own context (description, glossary terms, comments) talks
    about — governed columns are the likely citation target."""
    columns = doc.locator_hints.get("columns")
    if not isinstance(columns, list):
        return None
    context_toks = set(
        tokens(
            " ".join(
                (
                    doc.fields.get("description", ""),
                    doc.fields.get("glossary", ""),
                    doc.fields.get("comments", ""),
                )
            )
        )
    )
    best: tuple[float, float, str | None] = (0.0, 0.0, None)
    for column in columns:
        column_name = str(column)
        column_toks = tokens(column_name)
        score = overlap_score(query_toks, column_name.replace("_", " "))
        if score <= 0:
            continue
        context_hits = sum(1 for tok in column_toks if tok in context_toks)
        if (score, context_hits) > (best[0], best[1]):
            best = (score, context_hits, column_name)
    if best[2]:
        return {"column": best[2]}
    return None


def _best_entity_locator(
    doc: AssetSearchDocument,
    query_toks: tuple[str, ...],
) -> Mapping[str, Any] | None:
    try:
        schema = json.loads(doc.fields.get("schema", "{}"))
    except json.JSONDecodeError:
        schema = {}
    properties = schema.get("properties") if isinstance(schema, dict) else None
    if not isinstance(properties, Mapping):
        return None
    best: tuple[float, str | None] = (0.0, None)
    for key, value in properties.items():
        score = overlap_score(query_toks, f"{key} {value}")
        if score > best[0]:
            best = (score, str(key))
    if best[1]:
        return {"property": best[1]}
    return None


def _first_sheet_name(locator_hints: Mapping[str, Any]) -> str | None:
    state = locator_hints.get("state_json")
    if not isinstance(state, Mapping):
        return None
    sheets = state.get("sheets")
    if not isinstance(sheets, Mapping):
        return None
    for sheet in sheets.values():
        if isinstance(sheet, Mapping) and sheet.get("name"):
            return str(sheet["name"])
    return None


def _payload_source_type(doc: AssetSearchDocument) -> str | None:
    try:
        schema = json.loads(doc.fields.get("schema", "{}"))
    except json.JSONDecodeError:
        return None
    payload = schema.get("payload") if isinstance(schema, dict) else None
    if isinstance(payload, Mapping) and payload.get("source_type"):
        return str(payload["source_type"])
    source_type = schema.get("source_type") if isinstance(schema, dict) else None
    return str(source_type) if source_type else None
