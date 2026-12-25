"""Dry-run preview support for OpenAlex connector syncs."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Callable, Optional

from sqlmodel import Session, select

from backend.core.connectors.ingesters.record_ingester import record_source_path
from backend.core.connectors.sources.base import Stream, StreamRecord
from backend.core.connectors.sources.openalex.normalize import OpenAlexBatch
from backend.models.connectors.configs import ConnectorConfig
from backend.models.documents.documents import Document


def build_openalex_preview(
    *,
    session_factory: Callable[[], Session],
    connector: ConnectorConfig,
    stream: Stream,
    records: list[StreamRecord],
    batch: OpenAlexBatch,
    config: dict[str, Any],
) -> dict[str, Any]:
    with session_factory() as session:
        existing_docs = _existing_openalex_documents(session, connector)

    preview_records = []
    counts = {
        "new": 0,
        "modified": 0,
        "unchanged": 0,
        "failed_previously": 0,
        "skipped_permanent": 0,
    }
    for record in records:
        work_id = str(record.data.get("work_id") or "")
        state = _preview_record_state(
            work_id=work_id,
            updated_date=record.data.get("updated_date"),
            connector=connector,
            stream=stream,
            existing_docs=existing_docs,
        )
        counts[state] += 1
        preview_records.append(_preview_record(record.data, state))

    totals = {
        **counts,
        "records_found": len(preview_records),
        "records_to_process": counts["new"] + counts["modified"] + counts["failed_previously"],
        "records_to_skip": counts["unchanged"] + counts["skipped_permanent"],
        "works": len(batch.works),
        "authors": len(batch.authors),
        "institutions": len(batch.institutions),
        "authorships": len(batch.authorships),
        "coauthorship_edges": len(batch.coauthorship_edges),
        "tables_to_create": 5 if config["create_tables"] and batch.works else 0,
        "networks_to_create": (
            1 if config["create_tables"] and batch.authors and batch.coauthorship_edges else 0
        ),
    }

    return {
        "status": "openalex_preview",
        "connector_type": "openalex",
        "query": _preview_query(config),
        "totals": totals,
        "materializations": _preview_materializations(config["create_tables"]),
        "records": preview_records,
        "warnings": _preview_warnings(totals, config["max_works"]),
    }


def empty_openalex_preview(config: dict[str, Any], warning: str) -> dict[str, Any]:
    return {
        "status": "openalex_preview",
        "connector_type": "openalex",
        "records": [],
        "warnings": [warning],
        "query": _preview_query(config),
        "totals": _empty_preview_totals(),
        "materializations": _preview_materializations(config["create_tables"]),
    }


def _existing_openalex_documents(
    session: Session,
    connector: ConnectorConfig,
) -> dict[str, dict[str, Any]]:
    rows = session.exec(
        select(Document.source_path, Document.processing_status, Document.updated_at).where(
            Document.tenant_id == connector.tenant_id,
            Document.project_id == connector.project_id,
            Document.connector_config_id == connector.id,
        )
    ).all()
    return {
        str(source_path): {"status": status, "updated_at": updated_at}
        for source_path, status, updated_at in rows
        if source_path
    }


def _preview_record_state(
    *,
    work_id: str,
    updated_date: Any,
    connector: ConnectorConfig,
    stream: Stream,
    existing_docs: dict[str, dict[str, Any]],
) -> str:
    source_path = record_source_path(connector.id, stream.name, work_id)
    existing = existing_docs.get(source_path)
    if existing is None:
        return "new"
    if existing["status"] == "skipped_permanent":
        return "skipped_permanent"
    if existing["status"] == "failed":
        return "failed_previously"

    source_updated_at = _parse_openalex_datetime(updated_date)
    if source_updated_at and existing["updated_at"] and source_updated_at > existing["updated_at"]:
        return "modified"
    return "unchanged"


def _parse_openalex_datetime(value: Any) -> Optional[datetime]:
    if not isinstance(value, str) or not value.strip():
        return None
    raw = value.strip()
    if raw.endswith("Z"):
        raw = f"{raw[:-1]}+00:00"
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _preview_record(data: dict[str, Any], state: str) -> dict[str, Any]:
    return {
        "id": str(data.get("work_id") or ""),
        "title": str(data.get("title") or ""),
        "state": state,
        "publication_year": int(data.get("publication_year") or 0),
        "publication_date": str(data.get("publication_date") or ""),
        "cited_by_count": int(data.get("cited_by_count") or 0),
        "source_name": str(data.get("source_name") or ""),
        "type": str(data.get("type") or ""),
        "doi": str(data.get("doi") or ""),
        "authors": str(data.get("authors") or ""),
        "institutions": str(data.get("institutions") or ""),
        "author_count": int(data.get("author_count") or 0),
        "institution_count": int(data.get("institution_count") or 0),
        "primary_topic": str(data.get("primary_topic") or ""),
        "updated_date": str(data.get("updated_date") or ""),
    }


def _preview_query(config: dict[str, Any]) -> dict[str, Any]:
    return {
        "query": config["query"],
        "from_year": config["from_year"],
        "to_year": config["to_year"],
        "max_works": config["max_works"],
        "institution_id": config["institution_id"],
        "topic_id": config["topic_id"],
        "create_tables": config["create_tables"],
    }


def _empty_preview_totals() -> dict[str, int]:
    return {
        "new": 0,
        "modified": 0,
        "unchanged": 0,
        "failed_previously": 0,
        "skipped_permanent": 0,
        "records_found": 0,
        "records_to_process": 0,
        "records_to_skip": 0,
        "works": 0,
        "authors": 0,
        "institutions": 0,
        "authorships": 0,
        "coauthorship_edges": 0,
        "tables_to_create": 0,
        "networks_to_create": 0,
    }


def _preview_materializations(create_tables: bool) -> list[dict[str, str]]:
    if not create_tables:
        return [{"kind": "document", "name": "OpenAlex work documents"}]
    return [
        {"kind": "table", "name": "OpenAlex Works"},
        {"kind": "table", "name": "OpenAlex Authors"},
        {"kind": "table", "name": "OpenAlex Institutions"},
        {"kind": "table", "name": "OpenAlex Authorships"},
        {"kind": "table", "name": "OpenAlex Coauthorship Edges"},
        {"kind": "network", "name": "OpenAlex Coauthorship Network"},
    ]


def _preview_warnings(totals: dict[str, int], max_works: int) -> list[str]:
    warnings: list[str] = []
    if totals["records_found"] == max_works:
        warnings.append(
            "Preview reached the configured max_works limit; more matching "
            "OpenAlex works may exist."
        )
    if totals["coauthorship_edges"] > 10_000:
        warnings.append(
            "This subset creates a dense coauthorship graph; the network view may be busy."
        )
    return warnings
