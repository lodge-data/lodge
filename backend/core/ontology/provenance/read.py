"""Read-side helpers for ontology property provenance."""

from __future__ import annotations

import base64
import binascii
import json
import uuid
from collections.abc import Mapping
from datetime import datetime, timezone
from typing import Any, Sequence

from sqlalchemy import literal, tuple_
from sqlmodel import Session, col, select

from backend.core.ontology.branch_visibility import owned_by_clause, owner_of_label
from backend.models.knowledge.entity_profiles import EntityProfile
from backend.models.knowledge.ontology_property_provenance import OntologyPropertyProvenance
from backend.modules.asset_locators import format_locator_breadcrumb, validate_asset_locator
from backend.modules.assets import AssetKind
from backend.modules.ontology.entity_profiles.shared import PROFILE_FRESH

TARGET_ENTITY_PROPERTY = "entity_property"
TARGET_RELATIONSHIP_PROPERTY = "relationship_property"


# Callers pass a row's raw label; a merged branch's label names Main (any
# layered table answers the same), so every filter compares owners.
_TABLE = "ontology_property_provenance"


def _encode_provenance_cursor(created_at: datetime, row_id: uuid.UUID) -> str:
    payload = json.dumps([created_at.isoformat(), str(row_id)], separators=(",", ":")).encode(
        "utf-8"
    )
    return base64.urlsafe_b64encode(payload).decode("ascii").rstrip("=")


def _decode_provenance_cursor(cursor: str) -> tuple[datetime, uuid.UUID]:
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        values = json.loads(base64.urlsafe_b64decode(padded).decode("utf-8"))
        if not isinstance(values, list) or len(values) != 2:
            raise ValueError
        if not isinstance(values[0], str) or not isinstance(values[1], str):
            raise ValueError
        created_at = datetime.fromisoformat(values[0])
        if created_at.tzinfo is not None:
            raise ValueError
        row_id = uuid.UUID(values[1])
    except (
        ValueError,
        TypeError,
        UnicodeDecodeError,
        json.JSONDecodeError,
        binascii.Error,
    ):
        raise ValueError("invalid provenance cursor") from None
    return created_at, row_id


def _fresh_profile_property_summary(
    session: Session,
    *,
    entity_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    project_branch_id: uuid.UUID | None,
    property_name: str,
) -> dict[str, Any] | None:
    """Load one exact cached summary, never evidence-sized source rows."""

    profile = session.scalars(
        select(EntityProfile)
        .execution_options(include_all_project_branches=True)
        .where(
            col(EntityProfile.entity_id) == entity_id,
            col(EntityProfile.tenant_id).is_not_distinct_from(tenant_id),
            col(EntityProfile.project_id) == project_id,
            owned_by_clause(
                EntityProfile, owner_of_label(project_branch_id, table=_TABLE, session=session)
            ),
            col(EntityProfile.freshness_status) == PROFILE_FRESH,
        )
    ).one_or_none()
    if profile is None:
        return None
    summaries = (profile.provenance_summary or {}).get("property_summaries")
    summary = summaries.get(property_name) if isinstance(summaries, dict) else None
    return dict(summary) if isinstance(summary, dict) else None


def summarize_entity_property_provenance(
    session: Session,
    *,
    entity_id: uuid.UUID,
    entity_ids: Sequence[uuid.UUID] | None = None,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    project_branch_id: uuid.UUID | None,
) -> dict[str, dict[str, Any]] | None:
    """Return exact provenance summaries within one authorized scope.

    Fresh entity profiles persist compact, exact per-property summaries.  Use
    that read model when available.  Old or stale profiles return ``None`` so
    callers can report that exact metadata is unavailable without rescanning
    an evidence-sized history.
    """
    cached_profile = session.scalars(
        select(EntityProfile)
        .execution_options(include_all_project_branches=True)
        .where(
            col(EntityProfile.entity_id) == entity_id,
            col(EntityProfile.tenant_id).is_not_distinct_from(tenant_id),
            col(EntityProfile.project_id) == project_id,
            owned_by_clause(
                EntityProfile, owner_of_label(project_branch_id, table=_TABLE, session=session)
            ),
            col(EntityProfile.freshness_status) == PROFILE_FRESH,
        )
    ).one_or_none()
    if cached_profile is not None:
        cached = (cached_profile.provenance_summary or {}).get("property_summaries")
        if isinstance(cached, dict):
            return {
                str(name): dict(summary)
                for name, summary in cached.items()
                if isinstance(name, str) and isinstance(summary, dict)
            }
    return None


def list_entity_property_provenance(
    session: Session,
    *,
    entity_id: uuid.UUID,
    entity_ids: Sequence[uuid.UUID] | None = None,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    project_branch_id: uuid.UUID | None,
    property_name: str,
    limit: int = 50,
    cursor: str | None = None,
    reader: Any,
) -> dict[str, Any]:
    """One page of a property's provenance records, newest first.

    ``reader`` (an ``AuthUser``, a user id, or None) decides each record's
    cited passage: the quote and document title only when the reader may read
    that document's content, otherwise ``quote_withheld``.
    """

    output_locator = validate_asset_locator(
        AssetKind.ENTITY,
        {"property": property_name},
        role="property_name",
    )
    normalized_property = str(output_locator["property"]) if output_locator else property_name
    source_entity_ids = list(dict.fromkeys(entity_ids or [entity_id]))
    scope = (
        col(OntologyPropertyProvenance.entity_id).in_(source_entity_ids),
        col(OntologyPropertyProvenance.tenant_id).is_not_distinct_from(tenant_id),
        col(OntologyPropertyProvenance.project_id) == project_id,
        owned_by_clause(
            OntologyPropertyProvenance,
            owner_of_label(project_branch_id, table=_TABLE, session=session),
        ),
        col(OntologyPropertyProvenance.target_kind) == TARGET_ENTITY_PROPERTY,
        col(OntologyPropertyProvenance.property_name) == normalized_property,
    )
    # The authorized value's owner, not the selected branch, owns its evidence.
    # Keep the explicit tenant/project/owner predicates above authoritative.
    base_query = (
        select(OntologyPropertyProvenance)
        .where(*scope)
        .execution_options(include_all_project_branches=True)
    )
    cursor_values = _decode_provenance_cursor(cursor) if cursor else None
    cached_summary: dict[str, Any] | None = None
    if cursor_values is None:
        cached_summary = _fresh_profile_property_summary(
            session,
            entity_id=entity_id,
            tenant_id=tenant_id,
            project_id=project_id,
            project_branch_id=project_branch_id,
            property_name=normalized_property,
        )
    page_query = base_query.order_by(
        col(OntologyPropertyProvenance.created_at).desc(),
        col(OntologyPropertyProvenance.id).desc(),
    )
    if cursor_values:
        page_query = page_query.where(
            tuple_(
                col(OntologyPropertyProvenance.created_at),
                col(OntologyPropertyProvenance.id),
            )
            < tuple_(literal(cursor_values[0]), literal(cursor_values[1]))
        )
    rows = list(session.scalars(page_query.limit(limit + 1)).all())
    from backend.core.ontology.provenance.tabular_candidates import source_pages
    from backend.core.ontology.provenance.tabular_records import virtual_record

    candidates = source_pages(
        session,
        {
            "entity_ids": source_entity_ids,
            "project_id": project_id,
            "tenant_id": tenant_id,
            "branch_id": project_branch_id,
            "property_name": normalized_property,
            "cursor_time": cursor_values[0] if cursor_values else None,
            "cursor_id": cursor_values[1] if cursor_values else None,
            "page_limit": limit + 1,
        },
    )
    records = [_serialize(row) for row in rows]
    _present_citations(session, records, tenant_id=tenant_id, reader=reader)
    records.extend(virtual_record(candidate, normalized_property) for candidate in candidates)

    def record_key(record: dict[str, Any]) -> tuple[datetime, uuid.UUID]:
        stamp = datetime.fromisoformat(record["created_at"])
        if stamp.tzinfo is not None:
            stamp = stamp.astimezone(timezone.utc).replace(tzinfo=None)
        return stamp, uuid.UUID(record["id"])

    records.sort(key=record_key, reverse=True)
    has_more = len(records) > limit
    records = records[:limit]
    next_cursor = None
    if has_more:
        stamp, row_id = record_key(records[-1])
        next_cursor = _encode_provenance_cursor(stamp, row_id)
    response: dict[str, Any] = {
        "property_name": normalized_property,
        "records": records,
        "pagination": {
            "limit": limit,
            "has_more": has_more,
            "next_cursor": next_cursor,
        },
    }
    if candidates:
        # The materialized profile counts physical provenance, not virtual
        # source sets. Never present its smaller count as complete coverage.
        response["pagination"]["summary_status"] = "lazy_source_count"
    elif cached_summary is not None:
        response["summary"] = {
            key: cached_summary[key]
            for key in (
                "property_name",
                "evidence_count",
                "source_kinds",
                "has_conflict",
                "statuses",
                "latest_recorded_at",
            )
            if key in cached_summary
        }
        response["pagination"]["total"] = int(cached_summary.get("evidence_count") or 0)
    elif cursor_values is None:
        response["pagination"]["summary_status"] = "unavailable_profile_refresh"
        response["pagination"]["summary_reason"] = (
            "Exact provenance summary is available after a fresh entity profile materialization."
        )
    return response


def list_relationship_property_provenance(
    session: Session,
    *,
    relationship_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    project_branch_id: uuid.UUID | None,
    property_name: str,
    limit: int = 50,
) -> dict[str, Any]:
    output_locator = validate_asset_locator(
        AssetKind.ENTITY,
        {
            "relationship_id": str(relationship_id),
            "relationship_property": property_name,
        },
        role="property_name",
    )
    normalized_property = (
        str(output_locator["relationship_property"]) if output_locator else property_name
    )
    rows = list(
        session.scalars(
            select(OntologyPropertyProvenance)
            .where(col(OntologyPropertyProvenance.relationship_id) == relationship_id)
            .where(
                col(OntologyPropertyProvenance.tenant_id).is_not_distinct_from(tenant_id),
                col(OntologyPropertyProvenance.project_id) == project_id,
                owned_by_clause(
                    OntologyPropertyProvenance,
                    owner_of_label(project_branch_id, table=_TABLE, session=session),
                ),
            )
            .where(col(OntologyPropertyProvenance.target_kind) == TARGET_RELATIONSHIP_PROPERTY)
            .where(col(OntologyPropertyProvenance.property_name) == normalized_property)
            .order_by(col(OntologyPropertyProvenance.created_at).desc())
            .limit(limit)
            .execution_options(include_all_project_branches=True)
        ).all()
    )
    return {
        "property_name": normalized_property,
        "summary": _summaries(rows).get(
            normalized_property,
            _empty_summary(normalized_property),
        ),
        "records": [_serialize(row) for row in rows],
    }


def _summaries(rows: list[OntologyPropertyProvenance]) -> dict[str, dict[str, Any]]:
    grouped: dict[str, list[OntologyPropertyProvenance]] = {}
    for row in rows:
        grouped.setdefault(row.property_name, []).append(row)
    return {
        property_name: {
            "property_name": property_name,
            "evidence_count": len(items),
            "source_kinds": sorted({item.source_kind for item in items}),
            "has_conflict": len({item.value_fingerprint for item in items}) > 1,
            "statuses": sorted({item.status for item in items}),
            "latest_recorded_at": max(item.created_at for item in items).isoformat(),
        }
        for property_name, items in grouped.items()
    }


def _empty_summary(property_name: str) -> dict[str, Any]:
    return {
        "property_name": property_name,
        "evidence_count": 0,
        "source_kinds": [],
        "has_conflict": False,
        "statuses": [],
        "latest_recorded_at": None,
    }


def _serialize(row: OntologyPropertyProvenance) -> dict[str, Any]:
    source_kind = _asset_kind_or_none(row.source_kind)
    output_kind = AssetKind.ENTITY
    source_locator = _source_locator(row, source_kind)
    return {
        "id": str(row.id),
        "target_kind": row.target_kind,
        "property_name": row.property_name,
        "value_fingerprint": row.value_fingerprint,
        "value_type": row.value_type,
        "status": row.status,
        "source": {
            "kind": row.source_kind,
            "id": str(row.source_id),
            "locator": source_locator,
            "breadcrumb": _breadcrumb(source_kind, source_locator),
        },
        "output": {
            "kind": output_kind.value,
            "entity_id": str(row.entity_id) if row.entity_id else None,
            "relationship_id": str(row.relationship_id) if row.relationship_id else None,
            "locator": row.output_locator,
            "breadcrumb": _breadcrumb(output_kind, row.output_locator),
        },
        "mapping_id": str(row.mapping_id) if row.mapping_id else None,
        "materialization_run_id": (
            str(row.materialization_run_id) if row.materialization_run_id else None
        ),
        "source_transaction_id": (
            str(row.source_transaction_id) if row.source_transaction_id else None
        ),
        "document_id": str(row.document_id) if row.document_id else None,
        "document_chunk_id": str(row.document_chunk_id) if row.document_chunk_id else None,
        "source_columns": row.source_columns,
        "identity_values": row.identity_values,
        "emitter": row.emitter,
        "confidence": row.confidence,
        "projection_run_id": str(row.projection_run_id) if row.projection_run_id else None,
        "projector_id": row.projector_id,
        "write_scope": row.write_scope,
        "review_status": row.review_status,
        "created_at": row.created_at.isoformat(),
        "citation": _citation(row, source_locator),
    }


def _citation(
    row: OntologyPropertyProvenance, source_locator: Mapping[str, Any] | None
) -> dict[str, Any] | None:
    """The cited passage of a value asserted from a document, or None."""

    if row.quote is None or row.document_id is None:
        return None
    return {
        "document_id": str(row.document_id),
        "document_title": None,
        "page_number": (source_locator or {}).get("page_number"),
        "chunk_id": str(row.document_chunk_id) if row.document_chunk_id else None,
        "quote": row.quote,
        "quote_withheld": False,
        "verification": row.quote_verification,
    }


def _present_citations(
    session: Session,
    records: list[dict[str, Any]],
    *,
    tenant_id: uuid.UUID | None,
    reader: Any,
) -> None:
    """Name each cited document for a reader who may read it; withhold the quote
    (and the title) from one who may not."""

    from backend.modules.document_citations.access import readable_quote_documents

    citations = [record["citation"] for record in records if record["citation"]]
    readable = readable_quote_documents(
        session,
        (uuid.UUID(citation["document_id"]) for citation in citations),
        tenant_id=tenant_id,
        principal=reader,
    )
    for citation in citations:
        document = readable.get(uuid.UUID(citation["document_id"]))
        if document is None:
            citation["quote"] = None
            citation["quote_withheld"] = True
        else:
            citation["document_title"] = document.title


def _breadcrumb(kind: AssetKind | None, locator: Mapping[str, Any] | None) -> str | None:
    if kind is None:
        return None
    return format_locator_breadcrumb(kind, locator)


def _source_locator(
    row: OntologyPropertyProvenance,
    source_kind: AssetKind | None,
) -> Mapping[str, Any] | None:
    if row.source_locator:
        return row.source_locator
    if source_kind == AssetKind.DOCUMENT and row.document_chunk_id is not None:
        return {"chunk_id": str(row.document_chunk_id)}
    return None


def _asset_kind_or_none(value: str) -> AssetKind | None:
    try:
        return AssetKind(value)
    except ValueError:
        return None


__all__ = [
    "list_entity_property_provenance",
    "list_relationship_property_provenance",
    "summarize_entity_property_provenance",
]
