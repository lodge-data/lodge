"""Resolve an entity's extracted and explicitly attached source assets.

Entities accumulate ``source_documents`` (unioned on merge), but the
display fields ``__source_url__`` / ``__source_title__`` live on entity
properties and survive merges keeper-wins, so a merged entity knows all
its document ids while carrying at most one url/title. This module
recovers per-document provenance by consulting every entity in the
project that was extracted from the same document -- any sibling that
still carries the document's url/title fills it in.

Bulk-ingested corpora reference crawl documents that are not yet Lodge
document assets and carry their provenance only on entity properties.
Entities extracted from real document assets carry no such property, so
any source id that resolves to a row in ``documents`` takes that asset's
title directly -- this is what surfaces human-readable titles instead of
raw ids for project-native corpora.

Explicit source links complement that legacy extraction provenance. They
associate a resolved entity with a Document or exact DataTable row, without
copying source content into entity properties.
"""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import Sequence
from typing import Any

from sqlalchemy import text
from sqlmodel import Session, col, select

from backend.models.assets.edges import AssetEdge
from backend.models.documents.documents import Document
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_document_contributions import EntityDocumentContribution
from backend.models.tables.data_tables import DataTable
from backend.modules.assets import AssetKind
from backend.modules.ontology.entity_source_links import entity_source_links

# Crawled provenance is untrusted input; only web URLs may reach
# consumers that render clickable links (javascript: would execute).
_SAFE_URL_RE = re.compile(r"^https?://", re.IGNORECASE)


def _safe_url(url: str | None) -> str | None:
    if url and _SAFE_URL_RE.match(url):
        return url
    return None


def entity_source_listing(
    session: Session,
    entity: Entity,
    *,
    component_entity_ids: Sequence[uuid.UUID] | None = None,
    limit: int | None = None,
) -> list[dict[str, Any]]:
    """Return human-readable source assets for an entity and merged components.

    The entity's own properties win for its primary document; remaining
    documents resolve through sibling entities from the same document,
    then through the ``documents`` table for any source that is a real
    project document asset. Documents nobody can describe still appear with
    null url/title. Explicit links add any supported asset kind and its precise
    locator. The listing accounts for every source unless a caller requests a
    bound.
    """

    entity_ids = list(dict.fromkeys(component_entity_ids or [entity.id]))
    loaded_component_entities = session.scalars(
        select(Entity).where(
            col(Entity.project_id) == entity.project_id,
            col(Entity.id).in_(entity_ids),
        )
    ).all()
    component_entities_by_id = {
        component_entity.id: component_entity for component_entity in loaded_component_entities
    }
    component_entities = [
        component_entities_by_id[entity_id]
        for entity_id in entity_ids
        if entity_id in component_entities_by_id
    ]
    document_ids = list(
        dict.fromkeys(
            str(document_id)
            for component_entity in component_entities
            for document_id in (component_entity.source_documents or [])
            if document_id
        )
    )
    contribution_document_ids = session.scalars(
        select(EntityDocumentContribution.document_id)
        .where(
            col(EntityDocumentContribution.project_id) == entity.project_id,
            col(EntityDocumentContribution.entity_id).in_(entity_ids),
        )
        .order_by(
            col(EntityDocumentContribution.updated_at).asc(),
            col(EntityDocumentContribution.id).asc(),
        )
    ).all()
    document_ids = list(
        dict.fromkeys(
            [
                *document_ids,
                *(str(document_id) for document_id in contribution_document_ids),
            ]
        )
    )
    links = entity_source_links(
        session,
        project_id=entity.project_id,
        entity_ids=entity_ids,
    )
    if not document_ids and not links:
        return []
    provenance: dict[str, dict[str, str | None]] = {doc: {} for doc in document_ids}

    own = entity.properties or {}
    own_doc = str(own.get("__source_document__") or "")
    if own_doc in provenance and (own.get("__source_url__") or own.get("__source_title__")):
        provenance[own_doc] = {
            "url": own.get("__source_url__"),
            "title": own.get("__source_title__"),
        }

    unresolved = [doc for doc, found in provenance.items() if not found]
    if unresolved:
        rows = session.execute(
            text(
                "SELECT DISTINCT ON (properties->>'__source_document__') "
                "properties->>'__source_document__' AS doc, "
                "properties->>'__source_url__' AS url, "
                "properties->>'__source_title__' AS title "
                "FROM entities "
                "WHERE project_id = :project_id "
                "AND properties->>'__source_document__' = ANY(:docs) "
                "AND (properties->>'__source_url__' IS NOT NULL "
                "OR properties->>'__source_title__' IS NOT NULL)"
            ),
            {"project_id": entity.project_id, "docs": unresolved},
        ).all()
        for doc, url, title in rows:
            provenance[doc] = {"url": url, "title": title}

    # Real document assets carry their own title; resolve any source id
    # that maps to a project document (or a legacy project-less one) that
    # sibling provenance could not name. Compare ids as text so non-UUID
    # crawl ids simply miss instead of erroring.
    untitled = [doc for doc, found in provenance.items() if not found.get("title")]
    if untitled:
        doc_uuids: list[uuid.UUID] = []
        for raw_doc in untitled:
            try:
                doc_uuids.append(uuid.UUID(raw_doc))
            except (TypeError, ValueError):
                continue
        if doc_uuids:
            doc_rows = session.execute(
                text(
                    "SELECT id::text AS doc, title FROM documents "
                    "WHERE id = ANY(CAST(:doc_ids AS uuid[])) "
                    "AND (project_id = :project_id OR project_id IS NULL) "
                    "AND deleted_at IS NULL"
                ),
                {"project_id": entity.project_id, "doc_ids": doc_uuids},
            ).all()
            for doc, title in doc_rows:
                if title:
                    provenance[doc] = {**provenance[doc], "title": title}

    extracted_sources = [
        {
            "document_id": doc,
            "source_link_id": None,
            "asset_kind": AssetKind.DOCUMENT.value,
            "asset_id": doc,
            "locator": None,
            "url": _safe_url(found.get("url")),
            "title": found.get("title"),
            "association": "extracted",
        }
        for doc, found in provenance.items()
    ]
    attached_sources = _attached_source_listing(session, links)
    combined: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()
    for source in [*attached_sources, *extracted_sources]:
        locator_key = json.dumps(source.get("locator"), sort_keys=True, default=str)
        key = (str(source.get("asset_kind")), str(source.get("asset_id")), locator_key)
        if key in seen:
            continue
        seen.add(key)
        combined.append(source)
    return combined[:limit] if limit is not None else combined


def _attached_source_listing(session: Session, links: list[AssetEdge]) -> list[dict[str, Any]]:
    document_ids = [link.upstream_id for link in links if link.upstream_kind == "document"]
    datatable_ids = [link.upstream_id for link in links if link.upstream_kind == "datatable"]
    documents = (
        {
            row.id: row
            for row in session.scalars(
                select(Document).where(col(Document.id).in_(document_ids))
            ).all()
        }
        if document_ids
        else {}
    )
    datatables = (
        {
            row.id: row
            for row in session.scalars(
                select(DataTable).where(col(DataTable.id).in_(datatable_ids))
            ).all()
        }
        if datatable_ids
        else {}
    )
    rows: list[dict[str, Any]] = []
    for link in links:
        title: str | None = None
        url: str | None = None
        if link.upstream_kind == AssetKind.DOCUMENT.value:
            document = documents.get(link.upstream_id)
            if document is not None:
                title = document.title
                url = _safe_url(document.source_path)
        elif link.upstream_kind == AssetKind.DATATABLE.value:
            datatable = datatables.get(link.upstream_id)
            if datatable is not None:
                title = datatable.display_name
                url = _safe_url(datatable.source_path)
        rows.append(
            {
                "document_id": str(link.upstream_id) if link.upstream_kind == "document" else None,
                "source_link_id": str(link.id),
                "asset_kind": link.upstream_kind,
                "asset_id": str(link.upstream_id),
                "locator": link.locator,
                "url": url,
                "title": title,
                "association": "attached",
            }
        )
    return rows
