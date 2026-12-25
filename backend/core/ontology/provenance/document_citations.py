"""The document passages cited for an entity's property values.

One read for an app that shows, beside each value, the page and quote that
state it. It returns only citations: the provenance rows of values asserted
from a verified document quote. A citation of a document the reader may not
read is left out and counted, so the read names no document, page or quote the
reader could not open.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from typing import Any

from sqlmodel import Session, col, select

from backend.core.ontology.branch_visibility import owned_by_clause, owner_of_label
from backend.core.ontology.provenance.property_sources import ACTIVE_STATUS
from backend.core.ontology.provenance.read import (
    TARGET_ENTITY_PROPERTY,
    _asset_kind_or_none,
    _citation,
    _present_citations,
    _source_locator,
)
from backend.models.knowledge.ontology_property_provenance import OntologyPropertyProvenance

#: More citations than any one record carries; past it the read says it is incomplete.
MAX_CITATIONS = 500

_TABLE = "ontology_property_provenance"


def entity_document_citations(
    session: Session,
    *,
    entity_ids: Sequence[uuid.UUID],
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    project_branch_id: uuid.UUID | None,
    reader: Any,
    withheld_properties: frozenset[str] = frozenset(),
) -> dict[str, Any]:
    """Return ``{"properties": {name: [citation, ...]}, "withheld_count", "complete"}``.

    Each citation names the document, its title, the page, the chunk, the quote,
    the verification result and when it was recorded, newest first within a
    property. Only the citations of current values are read: a superseded or
    retracted value's citation is curation history, not the record. A property
    in ``withheld_properties`` (one the reader may not read) is left out before
    anything is counted, so ``withheld_count`` says nothing about it.
    """

    rows = list(
        session.scalars(
            select(OntologyPropertyProvenance)
            .where(
                col(OntologyPropertyProvenance.entity_id).in_(list(dict.fromkeys(entity_ids))),
                col(OntologyPropertyProvenance.tenant_id).is_not_distinct_from(tenant_id),
                col(OntologyPropertyProvenance.project_id) == project_id,
                owned_by_clause(
                    OntologyPropertyProvenance,
                    owner_of_label(project_branch_id, table=_TABLE, session=session),
                ),
                col(OntologyPropertyProvenance.target_kind) == TARGET_ENTITY_PROPERTY,
                col(OntologyPropertyProvenance.status) == ACTIVE_STATUS,
                col(OntologyPropertyProvenance.property_name).not_in(sorted(withheld_properties)),
                col(OntologyPropertyProvenance.quote).is_not(None),
                col(OntologyPropertyProvenance.document_id).is_not(None),
            )
            .order_by(
                col(OntologyPropertyProvenance.property_name),
                col(OntologyPropertyProvenance.created_at).desc(),
                col(OntologyPropertyProvenance.id).desc(),
            )
            .limit(MAX_CITATIONS + 1)
            .execution_options(include_all_project_branches=True)
        ).all()
    )
    complete = len(rows) <= MAX_CITATIONS
    records: list[dict[str, Any]] = [
        {
            "property_name": row.property_name,
            "recorded_at": row.created_at.isoformat(),
            "value_fingerprint": row.value_fingerprint,
            "citation": _citation(row, _source_locator(row, _asset_kind_or_none(row.source_kind))),
        }
        for row in rows[:MAX_CITATIONS]
    ]
    _present_citations(session, records, tenant_id=tenant_id, reader=reader)
    properties: dict[str, list[dict[str, Any]]] = {}
    withheld = 0
    for record in records:
        citation = record["citation"]
        if citation["quote_withheld"]:
            withheld += 1
            continue
        properties.setdefault(record["property_name"], []).append(
            {
                "document_id": citation["document_id"],
                "document_title": citation["document_title"],
                "page_number": citation["page_number"],
                "chunk_id": citation["chunk_id"],
                "quote": citation["quote"],
                "verification": citation["verification"],
                "recorded_at": record["recorded_at"],
                "value_fingerprint": record["value_fingerprint"],
            }
        )
    return {"properties": properties, "withheld_count": withheld, "complete": complete}


__all__ = ["MAX_CITATIONS", "entity_document_citations"]
