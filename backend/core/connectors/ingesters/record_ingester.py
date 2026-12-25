"""Ingest a stream record as a Document via the text pipeline.

Used by internal-state streams (Postgres, future API sources) where
the record is a dict payload, not file bytes. The ingester:

1. Builds a stable `source_path` from (connector_id, stream_name,
   primary_key_value) so the Documents-table dedup in future preview
   runs can identify already-ingested records.
2. Formats `record.data` as pretty-printed JSON text, unless the source
   provides an explicit `_lodge_document_text` override for a more
   readable corpus document.
3. Calls `pipeline.process_file` with `mime_type="text/plain"` and a
   `.txt` filename suffix so the extractor's plain-text fast path
   picks it up.

This bypass is deliberate: routing Postgres rows through the
HANDLERS registry would mean inventing a synthetic "records"
category with a "text" mode, which is overfitting to a dispatch
mechanism that was designed for file-type → handler resolution.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Callable, Optional

from backend.core.connectors.sources.base import Stream, StreamRecord

if TYPE_CHECKING:
    from sqlmodel import Session

    from backend.models.connectors.configs import ConnectorConfig

logger = logging.getLogger(__name__)


@dataclass
class RecordIngestResult:
    """Mirrors the ContentHandler result shape for uniformity."""

    status: str  # "processed" | "skipped" | "failed"
    document_id: Optional[Any] = None
    error: Optional[str] = None


def record_source_path(connector_id: Any, stream_name: str, primary_key: str) -> str:
    """The identifier a connector-ingested record is stored under.

    One grammar, one definition. Preview checks "has this been ingested",
    ingestion writes the row, and reply correlation joins a Gmail thread back
    to the object it answers -- three callers that must agree character for
    character, so the format lives here rather than being spelled out at each
    of them.
    """
    return f"{connector_id}:{stream_name}:{primary_key}"


async def ingest_record(
    *,
    record: StreamRecord,
    stream: Stream,
    connector: "ConnectorConfig",
    pipeline: Any,
    session_factory: Callable[[], "Session"],
) -> RecordIngestResult:
    """Turn one dict-payload record into a Document row via the pipeline.

    Raises are caught and turned into `RecordIngestResult(status="failed")`
    to match the contract of `ContentHandler.handle` so the
    StreamReader's internal-state branch can treat both paths the
    same way when updating `SyncResult`.
    """
    pk_field = stream.primary_key
    if isinstance(pk_field, list):
        # Composite PK: concatenate the values in declared order
        pk_values = [str(record.data.get(field, "")) for field in pk_field]
        pk_repr = "-".join(pk_values)
    else:
        pk_repr = str(record.data.get(pk_field, ""))

    if not pk_repr:
        return RecordIngestResult(
            status="failed",
            error=f"record missing primary key field {pk_field!r}",
        )

    # source_path is the same identifier preview uses to check "has
    # this already been ingested". Scoping to (connector, stream)
    # keeps records from different connectors or different tables
    # in the same DB from colliding.
    source_path = record_source_path(connector.id, stream.name, pk_repr)

    document_text = record.data.get("_lodge_document_text")
    if isinstance(document_text, str) and document_text.strip():
        payload = document_text.strip()
    else:
        # Pretty-print the record as JSON text. Sort keys so reruns with
        # unchanged data produce identical bytes (helps downstream
        # content-hash dedup in the pipeline, if it ever gets wired).
        try:
            payload = json.dumps(record.data, sort_keys=True, indent=2, default=str)
        except (TypeError, ValueError) as exc:
            return RecordIngestResult(
                status="failed",
                error=f"record not JSON-serializable: {type(exc).__name__}",
            )

    data_bytes = payload.encode("utf-8")
    # `.txt` suffix + text/plain mime both route through the
    # Feed synthesized records through the same Unstructured text path as uploaded files.
    filename = f"{source_path}.txt"
    title_override = record.data.get("_lodge_document_title")
    title = (
        title_override.strip()
        if isinstance(title_override, str) and title_override.strip()
        else f"{stream.name}:{pk_repr}"
    )

    metadata_override = record.data.get("_lodge_document_metadata")
    process_kwargs: dict[str, Any] = {
        "filename": filename,
        "data": data_bytes,
        "mime_type": "text/plain",
        "project_id": connector.project_id,
        "connector_config_id": connector.id,
        "title": title,
    }
    if isinstance(metadata_override, dict) and metadata_override:
        process_kwargs["extra_metadata"] = metadata_override

    try:
        result = await pipeline.process_file(**process_kwargs)
    except Exception as exc:
        logger.exception(
            "record_ingester.process_file crashed for %s",
            source_path,
        )
        return RecordIngestResult(status="failed", error=str(exc)[:500])

    return RecordIngestResult(
        status=result.status,
        document_id=result.document_id,
        error=result.error,
    )
