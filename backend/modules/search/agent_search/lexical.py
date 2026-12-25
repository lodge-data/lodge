"""Postgres lexical floor for agent-search candidate generation.

The zero-dependency candidate source: bounded ILIKE scans over asset
names/aliases/titles (``name_match``) and over descriptions, document
chunk text, report bodies, and table column descriptors
(``content_match``). Split from ``candidates`` so
the per-kind content scans can grow without crowding the vector and
OpenSearch sources.

Every query here is project fail-closed: each statement filters
``project_id`` in SQL (directly or through the owning workspace join),
and ILIKE inputs pass through :func:`_like_pattern` so tokens always
match literally.
"""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING, Any

import sqlalchemy as sa
from sqlmodel import Session, col, select

from backend.models.documents.documents import Document, DocumentChunk
from backend.models.documents.reports import Report
from backend.models.knowledge.entities import Entity
from backend.models.tables.data_tables import DataTable
from backend.modules.assets import AssetKind, gallery_visible_kinds
from backend.modules.search.agent_search.ranking import AssetKey

if TYPE_CHECKING:
    from backend.modules.search.agent_search.candidates import CandidatePool

_NAME_MATCH_LIMIT = 20


def name_match_candidates(
    pool: CandidatePool,
    session: Session,
    *,
    project_id: uuid.UUID,
    query_toks: tuple[str, ...],
) -> None:
    """Postgres lexical floor, generic over the asset-kind registry.

    Produces two rank lists: ``name_match`` (query tokens appear in the
    asset's name/aliases) and ``content_match`` (tokens appear in its
    description, document chunk text, report body, table column
    descriptors). Both are bounded per
    table and project-scoped in SQL.
    """
    if not query_toks:
        return
    name_ranked: list[tuple[float, AssetKey]] = []
    content_ranked: list[tuple[float, AssetKey]] = []

    def _ilike_any(column) -> Any:
        return sa.or_(*(column.ilike(_like_pattern(token), escape="\\") for token in query_toks))

    for info in gallery_visible_kinds():
        if not info.is_project_scoped:
            continue
        model = info.model_loader()
        if not hasattr(model, "project_id"):
            continue
        name_col = getattr(model, info.name_column, None)
        if name_col is None:
            continue
        kind = info.kind.value
        name_cols = [name_col]
        if model is Entity:
            name_cols.append(sa.func.array_to_string(Entity.aliases, " "))
        content_cols: list[Any] = []
        if model is Entity:
            content_cols.append(sa.cast(Entity.properties, sa.Text))
            content_cols.append(
                sa.literal_column(
                    "(SELECT string_agg(private.value::text, ' ') "
                    "FROM entity_restricted_properties private WHERE private.entity_id=entities.id)"
                )
            )
        description_col = getattr(model, "description", None)
        if description_col is not None:
            content_cols.append(description_col)
        if model is DataTable:
            content_cols.append(sa.cast(DataTable.columns, sa.Text))
        name_text = sa.func.concat_ws(" ", *name_cols)
        content_text = sa.func.concat_ws(" ", *content_cols) if content_cols else sa.literal("")
        stmt = (
            select(col(model.id), name_text, content_text)  # type: ignore[attr-defined]
            .where(col(model.project_id) == project_id)  # type: ignore[attr-defined]
            .where(sa.or_(*(_ilike_any(c) for c in name_cols + content_cols)))
            .limit(_NAME_MATCH_LIMIT)
        )
        if hasattr(model, "archived_at"):
            stmt = stmt.where(col(model.archived_at).is_(None))  # type: ignore[attr-defined]
        if hasattr(model, "deleted_at"):
            stmt = stmt.where(col(model.deleted_at).is_(None))  # type: ignore[attr-defined]
        for asset_id, name, content in session.exec(stmt).all():
            key = (kind, asset_id)
            name_hits = _token_hits(name, query_toks)
            if name_hits > 0:
                name_ranked.append((name_hits, key))
            content_hits = _token_hits(content, query_toks)
            if content_hits > 0:
                content_ranked.append((content_hits, key))

    reports = session.exec(
        select(Report.id, Report.title, Report.body_markdown)
        .where(Report.project_id == project_id)
        .where(sa.or_(_ilike_any(col(Report.title)), _ilike_any(col(Report.body_markdown))))
        .limit(_NAME_MATCH_LIMIT)
    ).all()
    for report_id, title, body in reports:
        key = ("report", report_id)
        title_hits = _token_hits(title, query_toks)
        if title_hits > 0:
            name_ranked.append((title_hits, key))
        body_hits = _token_hits(body, query_toks)
        if body_hits > 0:
            content_ranked.append((body_hits, key))

    _chunk_content_candidates(
        pool,
        session,
        project_id=project_id,
        query_toks=query_toks,
        content_ranked=content_ranked,
    )
    if name_ranked:
        pool.rank_lists["name_match"] = _dedupe_best_first(name_ranked)
    if content_ranked:
        pool.rank_lists["content_match"] = _dedupe_best_first(content_ranked)


def _chunk_content_candidates(
    pool: CandidatePool,
    session: Session,
    *,
    project_id: uuid.UUID,
    query_toks: tuple[str, ...],
    content_ranked: list[tuple[float, AssetKey]],
) -> None:
    """Match query tokens inside document chunk text; the best-matching
    chunk doubles as the hit's locator hint."""

    chunk_rows = session.exec(
        select(DocumentChunk.document_id, DocumentChunk.chunk_index, DocumentChunk.content)
        .join(Document, col(Document.id) == col(DocumentChunk.document_id))
        .where(Document.project_id == project_id)
        .where(col(Document.deleted_at).is_(None))
        .where(
            sa.or_(
                *(
                    col(DocumentChunk.content).ilike(_like_pattern(token), escape="\\")
                    for token in query_toks
                )
            )
        )
        .limit(_NAME_MATCH_LIMIT * 3)
    ).all()
    best_by_document: dict[AssetKey, tuple[float, int]] = {}
    for document_id, chunk_index, content in chunk_rows:
        hits = _token_hits(content, query_toks)
        if hits <= 0:
            continue
        key = (AssetKind.DOCUMENT.value, document_id)
        current = best_by_document.get(key)
        if current is None or hits > current[0]:
            best_by_document[key] = (hits, chunk_index)
    for key, (hits, chunk_index) in best_by_document.items():
        content_ranked.append((hits, key))
        pool.locator_hints.setdefault(key, {"chunk_index": chunk_index})


def _like_pattern(token: str) -> str:
    """Escape LIKE metacharacters so tokens always match literally.

    The tokenizer currently emits only [a-z0-9]+, but the ILIKE calls must
    stay safe if it ever widens to include ``_`` or ``%``.
    """
    escaped = token.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _dedupe_best_first(ranked: list[tuple[float, AssetKey]]) -> list[AssetKey]:
    ranked.sort(key=lambda item: item[0], reverse=True)
    ordered: list[AssetKey] = []
    seen: set[AssetKey] = set()
    for _, key in ranked:
        if key not in seen:
            seen.add(key)
            ordered.append(key)
    return ordered


def _token_hits(text: Any, query_toks: tuple[str, ...]) -> float:
    lowered = str(text or "").lower()
    return float(sum(1 for token in query_toks if token in lowered))
