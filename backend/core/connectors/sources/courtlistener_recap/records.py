"""Record projection helpers for CourtListener RECAP API rows."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from typing import Any, Optional

from backend.core.connectors.sources.courtlistener_recap.config import (
    CourtListenerRECAPConfigError,
    _stringify,
)


def _parse_datetime(value: Any) -> Optional[datetime]:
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
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _iso_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _record_id(resource: str, row: dict[str, Any]) -> str:
    row_id = row.get("id")
    if row_id is not None:
        return f"{resource}:{row_id}"
    uri = row.get("resource_uri")
    if isinstance(uri, str) and uri.strip():
        return f"{resource}:{uri.strip().rstrip('/').rsplit('/', 1)[-1]}"
    digest = hashlib.sha256(
        json.dumps(row, sort_keys=True, default=str).encode("utf-8")
    ).hexdigest()
    return f"{resource}:{digest[:24]}"


def _title_for_record(resource: str, row: dict[str, Any]) -> str:
    if resource == "recap_documents":
        description = _stringify(row.get("description"))
        doc_number = _stringify(row.get("document_number"))
        attachment_number = _stringify(row.get("attachment_number"))
        label = f"Document {doc_number}" if doc_number else "RECAP document"
        if attachment_number not in {None, "", "0"}:
            label = f"{label}-{attachment_number}"
        return f"{label}: {description}" if description else f"{label} {_record_id(resource, row)}"
    if resource == "docket_entries":
        entry_number = _stringify(row.get("entry_number"))
        description = _stringify(row.get("description"))
        label = f"Docket entry {entry_number}" if entry_number else "Docket entry"
        return f"{label}: {description}" if description else f"{label} {_record_id(resource, row)}"
    if resource == "dockets":
        case_name = _stringify(row.get("case_name")) or _stringify(row.get("case_name_full"))
        docket_number = _stringify(row.get("docket_number"))
        if case_name and docket_number:
            return f"{case_name} ({docket_number})"
        return case_name or docket_number or f"Docket {_record_id(resource, row)}"
    name = _stringify(row.get("name"))
    return name or f"{resource.replace('_', ' ').title()} {_record_id(resource, row)}"


def _document_text(resource: str, row: dict[str, Any], *, include_plain_text: bool) -> str:
    if resource == "recap_documents" and include_plain_text:
        plain_text = row.get("plain_text")
        if isinstance(plain_text, str) and plain_text.strip():
            return _metadata_prefix(resource, row) + "\n\n" + plain_text.strip()
    if resource == "docket_entries":
        return _docket_entry_text(row)
    return (
        _metadata_prefix(resource, row)
        + "\n\n"
        + json.dumps(row, sort_keys=True, indent=2, default=str)
    )


def _metadata_prefix(resource: str, row: dict[str, Any]) -> str:
    lines = [
        f"CourtListener resource: {resource}",
        f"CourtListener id: {_record_id(resource, row).split(':', 1)[1]}",
    ]
    for key in (
        "court",
        "docket",
        "docket_id",
        "docket_entry",
        "docket_entry_id",
        "document_number",
        "attachment_number",
        "date_filed",
        "date_created",
        "date_modified",
        "description",
        "absolute_url",
        "filepath_local",
    ):
        value = _stringify(row.get(key))
        if value:
            lines.append(f"{key}: {value}")
    return "\n".join(lines)


def _docket_entry_text(row: dict[str, Any]) -> str:
    lines = [_metadata_prefix("docket_entries", row)]
    description = _stringify(row.get("description"))
    if description:
        lines.extend(["", description])
    documents = row.get("recap_documents")
    if isinstance(documents, list) and documents:
        lines.append("")
        lines.append("RECAP documents on this docket entry:")
        for document in documents:
            if not isinstance(document, dict):
                continue
            title = _title_for_record("recap_documents", document)
            lines.append(f"- {title}")
            plain_text = document.get("plain_text")
            if isinstance(plain_text, str) and plain_text.strip():
                lines.append(plain_text.strip())
    lines.extend(["", json.dumps(row, sort_keys=True, indent=2, default=str)])
    return "\n".join(lines).strip()


def _row_to_record(resource: str, row: dict[str, Any], config: dict[str, Any]) -> dict[str, Any]:
    normalized = dict(row)
    normalized["lodge_record_id"] = _record_id(resource, row)
    normalized["_lodge_document_title"] = _title_for_record(resource, row)
    normalized["_lodge_document_text"] = _document_text(
        resource,
        row,
        include_plain_text=bool(config["include_plain_text"]),
    )
    normalized["_lodge_source_url"] = _stringify(row.get("absolute_url")) or _stringify(
        row.get("resource_uri")
    )
    normalized["synced_at"] = _iso_now()
    return normalized


def _has_plain_text(row: dict[str, Any]) -> bool:
    plain_text = row.get("plain_text")
    return isinstance(plain_text, str) and bool(plain_text.strip())


def _results(payload: dict[str, Any]) -> list[dict[str, Any]]:
    rows = payload.get("results")
    if not isinstance(rows, list):
        raise CourtListenerRECAPConfigError("CourtListener response did not include results list.")
    return [row for row in rows if isinstance(row, dict)]
