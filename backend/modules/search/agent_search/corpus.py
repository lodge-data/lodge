"""Candidate hydration: per-kind text fields and locator hints for ranked assets.

Ported from the research prototype, with one structural change: documents
are built for an explicit set of asset keys (the candidate frontier), never
the whole project corpus — hydration cost scales with the frontier, not the
project. Locator selection over the hydrated hints lives in
``agent_search.locators`` (fixture-specific hacks from the prototype, such
as hardcoded column names, are replaced there by generic overlap picks and
kind-canonical conventions).
"""

from __future__ import annotations

import json
import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Mapping

import sqlalchemy as sa
from sqlmodel import Session, col, select

from backend.models.assets.comments import AssetComment
from backend.models.assets.glossary_terms import AssetGlossaryTerm
from backend.models.assets.tags import AssetTag
from backend.models.documents.documents import DocumentChunk
from backend.models.documents.reports import Report
from backend.models.knowledge.glossary_terms import GlossaryTerm
from backend.modules.assets import AssetKind, gallery_visible_kinds
from backend.modules.quality import quality_status_for_assets
from backend.modules.search.agent_search.ranking import AssetKey

_SAFE_EXTRA_FIELDS: frozenset[str] = frozenset(
    {
        "aliases",
        "asset_refs",
        "body_markdown",
        "columns",
        "context_summary",
        "data_source_kind",
        "display_name",
        "edge_source_col",
        "edge_target_col",
        "edge_weight_col",
        "entity_type",
        "filters",
        "kind",
        "label",
        "materialized_text",
        "name",
        "node_id_col",
        "node_label_col",
        "operation_config",
        "operation_kind",
        "payload",
        "properties",
        "settings_json",
        "source_code",
        "source_name_at_publish",
        "source_type",
        "state_json",
        "title",
    }
)

_ASSET_KEY_BATCH_SIZE = 500


@dataclass(frozen=True)
class AssetSearchDocument:
    key: AssetKey
    name: str
    description: str
    fields: Mapping[str, str]
    tags: tuple[str, ...] = ()
    glossary_terms: tuple[str, ...] = ()
    quality_status: str = "no_rules"
    locator_hints: Mapping[str, Any] = field(default_factory=dict)


def build_asset_documents(
    session: Session,
    project_id: uuid.UUID,
    keys: set[AssetKey],
    *,
    include_archived: bool = False,
    table_sample_rows: int = 20,
    tenant_id: uuid.UUID | None = None,
) -> dict[AssetKey, AssetSearchDocument]:
    """Hydrate searchable documents for exactly ``keys`` (project-scoped).

    Keys whose asset lives in another project, is archived (unless
    included), or no longer exists are silently dropped — this is the
    fail-closed boundary for graph neighbors that point outside the
    caller's project. Tags, glossary terms, quality status, and comments
    are batched across the whole frontier (one query each) rather than
    issued per asset.
    """
    ids_by_kind: dict[str, set[uuid.UUID]] = defaultdict(set)
    for kind, asset_id in keys:
        ids_by_kind[kind].add(asset_id)

    rows_by_key: dict[AssetKey, tuple[str, Any]] = {}
    for info in gallery_visible_kinds():
        if not info.is_project_scoped:
            continue
        wanted = ids_by_kind.get(info.kind.value)
        if not wanted:
            continue
        model = info.model_loader()
        if not hasattr(model, "project_id"):
            continue
        stmt = (
            select(model)
            .where(col(model.project_id) == project_id)  # type: ignore[attr-defined]
            .where(col(model.id).in_(wanted))  # type: ignore[attr-defined]
        )
        if not include_archived and hasattr(model, "archived_at"):
            stmt = stmt.where(col(model.archived_at).is_(None))  # type: ignore[attr-defined]
        for row in session.scalars(stmt).all():
            row_id: uuid.UUID = row.id  # type: ignore[attr-defined]
            rows_by_key[(info.kind.value, row_id)] = (info.name_column, row)

    report_ids = ids_by_kind.get("report")
    if report_ids:
        reports = session.scalars(
            select(Report)
            .where(Report.project_id == project_id)
            .where(col(Report.id).in_(report_ids))
        ).all()
        for report in reports:
            rows_by_key[("report", report.id)] = ("title", report)

    if not rows_by_key:
        return {}
    found_keys = set(rows_by_key)
    tags_by_key = _labels_by_key(session, found_keys, AssetTag, AssetTag.label)
    glossary_by_key = _glossary_by_key(session, found_keys)
    comments_by_key = _comments_by_key(session, found_keys)
    quality_by_ref = quality_status_for_assets(session, list(found_keys), tenant_id=tenant_id)

    docs: dict[AssetKey, AssetSearchDocument] = {}
    for key, (name_column, row) in rows_by_key.items():
        body, locator_hints = _body_and_locators_for_row(
            session, key[0], row, table_sample_rows=table_sample_rows
        )
        tags = tags_by_key.get(key, ())
        glossary_terms = glossary_by_key.get(key, ())
        quality = quality_by_ref.get(key)
        fields = {
            "name": str(getattr(row, name_column, "") or ""),
            "description": str(getattr(row, "description", "") or ""),
            "body": body,
            "tags": " ".join(tags),
            "glossary": " ".join(glossary_terms),
            "schema": _safe_row_text(row),
            "comments": "\n".join(comments_by_key.get(key, ())),
        }
        docs[key] = AssetSearchDocument(
            key=key,
            name=fields["name"],
            description=fields["description"],
            fields=fields,
            tags=tags,
            glossary_terms=glossary_terms,
            quality_status=quality.value if quality is not None else "no_rules",
            locator_hints={k: v for k, v in locator_hints.items() if k != "access_units"},
        )
        if key[0] not in {"entity", "report"}:
            from backend.core.agent.pipeline_read_evidence import record_sources

            source: dict[str, Any] = {"asset_kind": key[0], "asset_id": str(key[1])}
            if key[0] == "document":
                source["properties"] = list(type(row).model_fields)
                source["document_units"] = locator_hints.get("access_units", [])
            record_sources(session, project_id, [source])
    return docs


def _labels_by_key(
    session: Session, keys: set[AssetKey], model: Any, label_column: Any
) -> dict[AssetKey, tuple[str, ...]]:
    grouped: dict[AssetKey, set[str]] = defaultdict(set)
    for batch in _asset_key_batches(keys):
        rows = session.exec(
            select(model.asset_kind, model.asset_id, label_column).where(
                sa.tuple_(col(model.asset_kind), col(model.asset_id)).in_(batch)
            )
        ).all()
        for kind, asset_id, label in rows:
            grouped[(str(kind), asset_id)].add(str(label))
    return {key: tuple(sorted(labels)) for key, labels in grouped.items()}


def _glossary_by_key(session: Session, keys: set[AssetKey]) -> dict[AssetKey, tuple[str, ...]]:
    grouped: dict[AssetKey, set[str]] = defaultdict(set)
    for batch in _asset_key_batches(keys):
        rows = session.exec(
            select(
                AssetGlossaryTerm.asset_kind,
                AssetGlossaryTerm.asset_id,
                GlossaryTerm.term,
            )
            .join(GlossaryTerm, col(AssetGlossaryTerm.term_id) == col(GlossaryTerm.id))
            .where(
                sa.tuple_(
                    col(AssetGlossaryTerm.asset_kind),
                    col(AssetGlossaryTerm.asset_id),
                ).in_(batch)
            )
        ).all()
        for kind, asset_id, term in rows:
            grouped[(str(kind), asset_id)].add(str(term))
    return {key: tuple(sorted(terms)) for key, terms in grouped.items()}


#: Most-recent comments contributing per asset (prototype behavior).
_COMMENTS_PER_ASSET = 10


def _comments_by_key(session: Session, keys: set[AssetKey]) -> dict[AssetKey, tuple[str, ...]]:
    grouped: dict[AssetKey, list[str]] = defaultdict(list)
    for batch in _asset_key_batches(keys):
        rows = session.exec(
            select(AssetComment.asset_kind, AssetComment.asset_id, AssetComment.body)
            .where(
                sa.tuple_(
                    col(AssetComment.asset_kind),
                    col(AssetComment.asset_id),
                ).in_(batch)
            )
            .where(col(AssetComment.deleted_at).is_(None))
            .order_by(col(AssetComment.created_at).desc())
        ).all()
        for kind, asset_id, body in rows:
            bodies = grouped[(str(kind), asset_id)]
            if len(bodies) < _COMMENTS_PER_ASSET:
                bodies.append(body)
    return {key: tuple(bodies) for key, bodies in grouped.items()}


def _asset_key_batches(keys: set[AssetKey]) -> list[list[AssetKey]]:
    ordered = list(keys)
    return [
        ordered[index : index + _ASSET_KEY_BATCH_SIZE]
        for index in range(0, len(ordered), _ASSET_KEY_BATCH_SIZE)
    ]


def _body_and_locators_for_row(
    session: Session,
    kind: str,
    row: Any,
    *,
    table_sample_rows: int,
) -> tuple[str, Mapping[str, Any]]:
    if kind == "report":
        body = str(getattr(row, "body_markdown", "") or "")
        return body, {"sections": _markdown_sections(body)}
    if kind == AssetKind.DOCUMENT.value:
        chunks = session.scalars(
            select(DocumentChunk)
            .where(col(DocumentChunk.document_id) == row.id)
            .order_by(col(DocumentChunk.chunk_index))
        ).all()
        return (
            "\n".join(chunk.content for chunk in chunks),
            {
                "access_units": [{"kind": "chunk", "id": str(chunk.id)} for chunk in chunks],
                "chunks": [
                    {"content": chunk.content, "locator": _chunk_locator(chunk)} for chunk in chunks
                ],
            },
        )
    if kind == AssetKind.DATATABLE.value:
        body_parts = [
            " ".join(str(coldef.get("name", "")) for coldef in (row.columns or [])),
        ]
        return (
            "\n".join(part for part in body_parts if part),
            {
                "columns": [str(coldef.get("name", "")) for coldef in (row.columns or [])],
            },
        )
    if kind == AssetKind.TRANSFORM.value:
        source_code = str(getattr(row, "source_code", "") or "")
        return source_code, {"line_count": len(source_code.splitlines()) or 1}
    if kind == AssetKind.NETWORK_MAPPING.value:
        config_fields = {
            attr: str(value)
            for attr in _NETWORK_MAPPING_CONFIG_FIELDS
            if (value := getattr(row, attr, None))
        }
        return " ".join(config_fields.values()), {"config_fields": config_fields}
    locator_hints: dict[str, Any] = {}
    for attr in ("state_json", "payload", "properties"):
        value = getattr(row, attr, None)
        if value is not None:
            locator_hints[attr] = value
    body = str(getattr(row, "materialized_text", "") or "")
    sections = _markdown_sections(body)
    if sections:
        locator_hints["sections"] = sections
    return body, locator_hints


#: Column-role config fields that make a network mapping addressable.
_NETWORK_MAPPING_CONFIG_FIELDS = (
    "node_id_col",
    "node_label_col",
    "edge_source_col",
    "edge_target_col",
    "edge_weight_col",
)


def _chunk_locator(chunk: DocumentChunk) -> dict[str, Any]:
    chunk_ref = (chunk.metadata_json or {}).get("chunk_ref")
    if chunk_ref:
        return {"chunk_ref": str(chunk_ref)}
    return {"chunk_index": chunk.chunk_index}


def _safe_row_text(row: Any) -> str:
    data: dict[str, Any] = {}
    raw = getattr(row, "__dict__", {})
    if not isinstance(raw, dict):
        return ""
    for key, value in raw.items():
        if key.startswith("_") or key not in _SAFE_EXTRA_FIELDS:
            continue
        data[key] = value
    return _json_text(data)


def _markdown_sections(markdown: str) -> list[str]:
    sections: list[str] = []
    for line in markdown.splitlines():
        stripped = line.strip()
        if not stripped.startswith("#"):
            continue
        title = stripped.lstrip("#").strip()
        if title:
            sections.append(title)
    return sections


def _json_text(value: Any) -> str:
    # default=str coerces UUIDs/datetimes; callers only pass str-keyed data.
    return json.dumps(value, sort_keys=True, default=str)


def _json_scalar(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return str(value)
