"""Per-table DataTable asset materialization for web corpus sync."""

from __future__ import annotations

import hashlib
import json
import uuid
from typing import Any

import pandas as pd
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, col, select

from backend.core.tables.ingestion.core import (
    create_table_from_dataframe,
    find_datatable_by_content_hash,
    sanitize_and_deduplicate_columns,
)
from backend.models.assets.edges import EmitterEnvelope
from backend.models.pipelines.pipeline_run_outputs import PipelineRunOutput
from backend.models.pipelines.pipeline_runs import PipelineAuditEntry, PipelineRun
from backend.models.tables.data_tables import DataTable
from backend.models.web_corpus import (
    WebCorpus,
    WebCorpusDataTable,
    WebCorpusDocument,
    WebCrawlFetch,
)
from backend.modules.asset_graph.core.downstream_policy import DOWNSTREAM_POLICY_PIPELINE_DEFERRED
from backend.modules.assets import AssetKind
from backend.modules.lineage.service import record_edge
from backend.modules.web_corpus.text_cleaning import strip_nul_text

TABLE_SYNC_PIPELINE_TYPE = "web_corpus_table_sync"
SOURCE_METADATA_COLUMNS = (
    "source_url",
    "source_page_title",
    "source_table_index",
    "source_row_index",
)
MIN_NONEMPTY_TABLE_CELLS = 6
MIN_DISTINCT_TABLE_VALUES = 4
GENERIC_COLUMN_NAMES = {
    "",
    "-",
    "field",
    "info",
    "item",
    "label",
    "name",
    "table",
    "text",
    "unnamed",
    "value",
}


def table_payloads(structured: dict[str, Any]) -> list[dict[str, Any]]:
    tables = structured.get("tables")
    if not isinstance(tables, list):
        return []
    return [table for table in tables if isinstance(table, dict)]


def is_materializable_table(
    table: dict[str, Any],
    *,
    min_rows: int,
    min_columns: int,
) -> bool:
    columns = table.get("columns")
    rows = table.get("rows")
    if not isinstance(columns, list) or not isinstance(rows, list):
        return False
    if len(columns) < min_columns or len(rows) < min_rows:
        return False
    normalized_columns = [_normalize_cell(column) for column in columns]
    informative_columns = [
        column for column in normalized_columns if column not in GENERIC_COLUMN_NAMES
    ]
    if len(set(informative_columns)) < min_columns:
        return False

    nonempty_rows: set[tuple[str, ...]] = set()
    nonempty_cells = 0
    distinct_values: set[str] = set()
    for row in rows:
        if not isinstance(row, list):
            continue
        normalized_cells = tuple(_normalize_cell(cell) for cell in row[: len(columns)])
        populated_cells = [cell for cell in normalized_cells if cell]
        if populated_cells:
            nonempty_rows.add(normalized_cells)
            nonempty_cells += len(populated_cells)
            distinct_values.update(populated_cells)
    return (
        len(nonempty_rows) >= min_rows
        and nonempty_cells >= max(MIN_NONEMPTY_TABLE_CELLS, min_rows * min_columns)
        and len(distinct_values) >= MIN_DISTINCT_TABLE_VALUES
    )


def sync_table_payload(
    *,
    session: Session,
    corpus: WebCorpus,
    fetch: WebCrawlFetch,
    pipeline_run: PipelineRun,
    table: dict[str, Any],
    quality_score: float,
) -> str:
    table_index = int(table.get("table_index") or 0)
    existing_mapping = session.scalars(
        select(WebCorpusDataTable)
        .where(WebCorpusDataTable.corpus_id == corpus.id)
        .where(WebCorpusDataTable.fetch_id == fetch.id)
        .where(WebCorpusDataTable.table_index == table_index)
    ).first()
    if existing_mapping is not None:
        _repair_existing_mapping_document_link(
            session,
            corpus=corpus,
            fetch=fetch,
            pipeline_run=pipeline_run,
            mapping=existing_mapping,
            table=table,
            quality_score=quality_score,
        )
        return "skipped"

    table_fingerprint = _table_fingerprint(table)
    existing_datatable = find_datatable_by_content_hash(
        session,
        corpus.project_id,
        table_fingerprint,
    )
    document_id = _document_id_for_fetch(session, corpus=corpus, fetch=fetch)
    dataframe = _dataframe_for_table(table, fetch=fetch)
    display_name = _display_name(fetch=fetch, table=table, table_fingerprint=table_fingerprint)
    source_url = fetch.final_url or fetch.requested_url
    datatable = create_table_from_dataframe(
        session=session,
        project_id=corpus.project_id,
        display_name=display_name,
        df=dataframe,
        source_filename=f"web-table-{table_index}.parquet",
        source_path=f"{source_url}#web-table-{table_index}",
        document_id=document_id,
        content_hash=table_fingerprint,
        downstream_policy=DOWNSTREAM_POLICY_PIPELINE_DEFERRED,
        materialization_context={
            "web_corpus_id": str(corpus.id),
            "web_crawl_fetch_id": str(fetch.id),
            "web_crawl_url_id": str(fetch.url_id),
            "web_table_index": table_index,
        },
    )
    status = "deduplicated" if existing_datatable is not None else "materialized"
    _record_mapping(
        session,
        corpus=corpus,
        fetch=fetch,
        pipeline_run=pipeline_run,
        datatable=datatable,
        document_id=document_id,
        table=table,
        table_fingerprint=table_fingerprint,
        status=status,
        quality_score=quality_score,
    )
    _record_output(session, pipeline_run=pipeline_run, corpus=corpus, datatable=datatable)
    _record_lineage(
        session,
        corpus=corpus,
        fetch=fetch,
        pipeline_run=pipeline_run,
        datatable=datatable,
        document_id=document_id,
        table=table,
        quality_score=quality_score,
    )
    audit_table_sync(
        session,
        pipeline_run=pipeline_run,
        fetch=fetch,
        action=status,
        details={
            "datatable_id": str(datatable.id),
            "table_index": table_index,
            "row_count": len(table.get("rows") or []),
            "column_count": len(table.get("columns") or []),
        },
    )
    session.commit()
    return status


def audit_table_sync(
    session: Session,
    *,
    pipeline_run: PipelineRun,
    fetch: WebCrawlFetch,
    action: str,
    details: dict[str, Any] | None = None,
) -> None:
    session.add(
        PipelineAuditEntry(
            tenant_id=pipeline_run.tenant_id,
            run_id=pipeline_run.id,
            item_id=str(fetch.id),
            action=action,
            details={
                "url": fetch.final_url or fetch.requested_url,
                "status_code": fetch.status_code,
                **(details or {}),
            },
            reasoning=TABLE_SYNC_PIPELINE_TYPE,
        )
    )


def _record_mapping(
    session: Session,
    *,
    corpus: WebCorpus,
    fetch: WebCrawlFetch,
    pipeline_run: PipelineRun,
    datatable: DataTable,
    document_id: uuid.UUID | None,
    table: dict[str, Any],
    table_fingerprint: str,
    status: str,
    quality_score: float,
) -> None:
    row = WebCorpusDataTable(
        tenant_id=corpus.tenant_id,
        corpus_id=corpus.id,
        project_id=corpus.project_id,
        fetch_id=fetch.id,
        url_id=fetch.url_id,
        datatable_id=datatable.id,
        document_id=document_id,
        pipeline_run_id=pipeline_run.id,
        status=status,
        source_url=fetch.final_url or fetch.requested_url,
        table_index=int(table.get("table_index") or 0),
        table_key=str(table.get("table_id") or f"web-table-{table.get('table_index') or 0}")[:256],
        table_fingerprint=table_fingerprint,
        row_count=len(table.get("rows") or []),
        column_count=len(table.get("columns") or []),
        quality_score=quality_score,
        materialized_at=utcnow(),
        metadata_json={
            "caption": strip_nul_text(str(table.get("caption") or "")) or None,
            "source_title": strip_nul_text(fetch.title or "") or None,
            "source_full_title": _full_source_title(fetch),
            "datatable_display_name": datatable.display_name,
        },
    )
    try:
        with session.begin_nested():
            session.add(row)
    except IntegrityError:
        return


def _repair_existing_mapping_document_link(
    session: Session,
    *,
    corpus: WebCorpus,
    fetch: WebCrawlFetch,
    pipeline_run: PipelineRun,
    mapping: WebCorpusDataTable,
    table: dict[str, Any],
    quality_score: float,
) -> None:
    document_id = _document_id_for_fetch(session, corpus=corpus, fetch=fetch)
    if document_id is None:
        return

    changed = False
    if mapping.document_id is None:
        mapping.document_id = document_id
        changed = True

    datatable = session.get(DataTable, mapping.datatable_id)
    if datatable is not None and datatable.document_id is None:
        datatable.document_id = document_id
        changed = True

    if datatable is not None:
        _record_lineage(
            session,
            corpus=corpus,
            fetch=fetch,
            pipeline_run=pipeline_run,
            datatable=datatable,
            document_id=document_id,
            table=table,
            quality_score=quality_score,
        )

    if changed:
        audit_table_sync(
            session,
            pipeline_run=pipeline_run,
            fetch=fetch,
            action="repaired_document_link",
            details={
                "datatable_id": str(mapping.datatable_id),
                "document_id": str(document_id),
                "table_index": mapping.table_index,
            },
        )
        session.commit()


def _record_output(
    session: Session,
    *,
    pipeline_run: PipelineRun,
    corpus: WebCorpus,
    datatable: DataTable,
) -> None:
    try:
        with session.begin_nested():
            session.add(
                PipelineRunOutput(
                    tenant_id=corpus.tenant_id,
                    pipeline_run_id=pipeline_run.id,
                    asset_kind=AssetKind.DATATABLE.value,
                    asset_id=datatable.id,
                )
            )
    except IntegrityError:
        return


def _record_lineage(
    session: Session,
    *,
    corpus: WebCorpus,
    fetch: WebCrawlFetch,
    pipeline_run: PipelineRun,
    datatable: DataTable,
    document_id: uuid.UUID | None,
    table: dict[str, Any],
    quality_score: float,
) -> None:
    extra = {
        "web_crawl_fetch_id": str(fetch.id),
        "web_crawl_url_id": str(fetch.url_id),
        "web_table_index": table.get("table_index"),
        "quality_score": quality_score,
    }
    emitter = EmitterEnvelope(
        run_id=pipeline_run.id,
        tool_name=TABLE_SYNC_PIPELINE_TYPE,
        extra=extra,
    )
    record_edge(
        session,
        upstream_kind=AssetKind.WEB_CORPUS,
        upstream_id=corpus.id,
        downstream_kind=AssetKind.DATATABLE,
        downstream_id=datatable.id,
        edge_type="produces",
        tenant_id=corpus.tenant_id,
        emitter=emitter,
    )
    if document_id is not None:
        record_edge(
            session,
            upstream_kind=AssetKind.DOCUMENT,
            upstream_id=document_id,
            downstream_kind=AssetKind.DATATABLE,
            downstream_id=datatable.id,
            edge_type="derived_from",
            tenant_id=corpus.tenant_id,
            downstream_locator={"table_index": int(table.get("table_index") or 0)},
            emitter=emitter,
        )


def _dataframe_for_table(table: dict[str, Any], *, fetch: WebCrawlFetch) -> pd.DataFrame:
    raw_columns = [strip_nul_text(str(column or "")) for column in table.get("columns") or []]
    columns = sanitize_and_deduplicate_columns([*raw_columns, *SOURCE_METADATA_COLUMNS])
    table_index = int(table.get("table_index") or 0)
    source_url = fetch.final_url or fetch.requested_url
    rows: list[list[object]] = []
    for row_index, raw_row in enumerate(table.get("rows") or []):
        row_values = list(raw_row) if isinstance(raw_row, list) else []
        normalized = [
            strip_nul_text(str(value)) if value is not None else "" for value in row_values
        ]
        normalized = [
            *normalized[: len(raw_columns)],
            *([""] * max(0, len(raw_columns) - len(normalized))),
        ]
        rows.append(
            [
                *normalized,
                source_url,
                strip_nul_text(fetch.title or ""),
                table_index,
                row_index,
            ]
        )
    return pd.DataFrame(rows, columns=columns)


def _table_fingerprint(table: dict[str, Any]) -> str:
    payload = {
        "columns": table.get("columns") or [],
        "rows": table.get("rows") or [],
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _normalize_cell(value: object) -> str:
    return " ".join(strip_nul_text(str(value or "")).lower().split())


def _display_name(
    *,
    fetch: WebCrawlFetch,
    table: dict[str, Any],
    table_fingerprint: str,
) -> str:
    caption = strip_nul_text(str(table.get("caption") or "")).strip()
    title = caption or strip_nul_text(fetch.title or "") or fetch.final_url or fetch.requested_url
    suffix = table_fingerprint[:8]
    return " ".join(f"web {suffix} {title}".split())[:256]


def _full_source_title(fetch: WebCrawlFetch) -> str | None:
    metadata = fetch.metadata_json or {}
    value = metadata.get("full_title")
    if isinstance(value, str) and value:
        return value
    return strip_nul_text(fetch.title or "") or None


def _document_id_for_fetch(
    session: Session,
    *,
    corpus: WebCorpus,
    fetch: WebCrawlFetch,
) -> uuid.UUID | None:
    return session.scalars(
        select(WebCorpusDocument.document_id)
        .where(WebCorpusDocument.corpus_id == corpus.id)
        .where(WebCorpusDocument.fetch_id == fetch.id)
        .where(WebCorpusDocument.status == "materialized")
        .where(col(WebCorpusDocument.document_id).is_not(None))
        .limit(1)
    ).first()


def utcnow():
    from backend.models.base import utcnow as model_utcnow

    return model_utcnow()


__all__ = [
    "TABLE_SYNC_PIPELINE_TYPE",
    "audit_table_sync",
    "is_materializable_table",
    "sync_table_payload",
    "table_payloads",
    "utcnow",
]
