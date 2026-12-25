"""Shared transform input resolution.

Transforms store ``inputs`` as JSON so they can point at different asset
kinds without schema churn. The executors need a stricter runtime shape:
named inputs staged as DataFrames plus concrete asset refs for lineage.
This module is that boundary.
"""

from __future__ import annotations

import json
import re
import uuid
from dataclasses import dataclass, field
from typing import Any, Iterable

from sqlalchemy import func
from sqlmodel import Session, col, select

from backend.core.transforms.direct_input import resolve_direct_input as _resolve_direct_input
from backend.models.connectors.configs import ConnectorConfig
from backend.models.documents.documents import Document, DocumentChunk
from backend.models.tables.data_tables import DataTable
from backend.models.transforms import Transform
from backend.modules.assets import AssetKind, get_kind

_INPUT_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
_DOCUMENT_INPUT_COLUMNS = [
    "id",
    "document_id",
    "title",
    "source_path",
    "mime_type",
    "kind",
    "connector_id",
    "connector_config_id",
    "processing_status",
    "chunk_count",
    "content",
    "text",
    "metadata",
    "metadata_json",
    "created_at",
    "updated_at",
]


@dataclass(frozen=True)
class ResolvedInputAsset:
    kind: AssetKind
    id: uuid.UUID
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class ResolvedTransformInput:
    name: str
    kind: AssetKind
    datatable: DataTable | None = None
    dataframe: Any | None = None
    input_assets: list[ResolvedInputAsset] = field(default_factory=list)
    source_entry: dict[str, Any] = field(default_factory=dict)


class TransformInputResolutionError(ValueError):
    """Raised when transform input declarations cannot be resolved."""


_MSG_INPUT_MISSING_NAME = (
    "input is missing a 'name' field; declare a Python/SQL identifier "
    "name on each entry in inputs[]"
)
_MSG_INPUT_BAD_NAME = "input name must be a valid Python identifier; got"
_MSG_INPUT_DUP_NAME = "duplicate input name: each entry in inputs[] must have a unique name"
_MSG_INPUT_NOT_FOUND = "an input id does not resolve to an asset in this project"
_MSG_INPUT_CROSS_PROJECT = (
    "an input belongs to a different project; transforms can only read assets in their own project"
)
_MSG_INPUT_BAD_PG_NAME = "an input DataTable has an unsafe pg_table_name; refusing to read"
_MSG_UNSUPPORTED_QUERY_KIND = "query-backed transform inputs currently support kind='document'"


def is_query_input(entry: dict[str, Any]) -> bool:
    return entry.get("mode") == "query" or isinstance(entry.get("where"), dict)


def validate_input_name(value: Any) -> str:
    if not isinstance(value, str) or not value:
        raise TransformInputResolutionError(_MSG_INPUT_MISSING_NAME)
    if not _INPUT_NAME_RE.fullmatch(value):
        raise TransformInputResolutionError(f"{_MSG_INPUT_BAD_NAME} {value!r}")
    return value


def resolve_transform_inputs(
    session: Session,
    transform: Transform,
    *,
    require_names: bool,
    row_cap: int | None = None,
    error_cls: type[Exception] = TransformInputResolutionError,
) -> list[ResolvedTransformInput]:
    """Resolve ``transform.inputs`` into executor-ready inputs.

    Direct DataTable inputs remain DataTables so the staging layer can use
    the live parquet transaction fast path. Document inputs and document
    queries resolve to in-memory DataFrames whose rows are already scoped
    to the transform project.
    """

    seen_names: set[str] = set()
    resolved: list[ResolvedTransformInput] = []
    for entry in transform.inputs or []:
        if not isinstance(entry, dict):
            raise error_cls("every entry in inputs[] must be a dict")

        try:
            name = _input_name(entry, require_names=require_names)
            if is_query_input(entry):
                resolved_entry = _resolve_query_input(
                    session,
                    transform,
                    entry,
                    name=name,
                    row_cap=row_cap,
                )
            else:
                resolved_entry = _resolve_direct_input(session, transform, entry, name=name)
            normalized_name = resolved_entry.name.lower()
            if normalized_name in seen_names:
                raise TransformInputResolutionError(_MSG_INPUT_DUP_NAME)
            seen_names.add(normalized_name)
            resolved.append(resolved_entry)
        except TransformInputResolutionError as exc:
            raise error_cls(str(exc)) from exc

    from backend.core.tables.source_freshness import assert_sources_present

    assert_sources_present(
        session, [item.datatable for item in resolved if item.datatable is not None], error_cls
    )
    return resolved


def resolved_lineage_assets(
    inputs: Iterable[ResolvedTransformInput],
) -> list[ResolvedInputAsset]:
    out: list[ResolvedInputAsset] = []
    seen: set[tuple[AssetKind, uuid.UUID]] = set()
    for entry in inputs:
        for asset in entry.input_assets:
            key = (asset.kind, asset.id)
            if key in seen:
                continue
            seen.add(key)
            out.append(asset)
    return out


def query_connector_id_for_entry(entry: dict[str, Any]) -> uuid.UUID | None:
    if not isinstance(entry, dict) or not is_query_input(entry):
        return None
    try:
        if AssetKind(str(entry.get("kind"))) != AssetKind.DOCUMENT:
            return None
        return _connector_id_from_where(entry)
    except (TypeError, ValueError, TransformInputResolutionError):
        return None


def _input_name(entry: dict[str, Any], *, require_names: bool) -> str | None:
    value = entry.get("name")
    if value is None:
        if require_names:
            raise TransformInputResolutionError(_MSG_INPUT_MISSING_NAME)
        return None
    return validate_input_name(value)


def _resolve_query_input(
    session: Session,
    transform: Transform,
    entry: dict[str, Any],
    *,
    name: str | None,
    row_cap: int | None,
) -> ResolvedTransformInput:
    if name is None:
        raise TransformInputResolutionError(_MSG_INPUT_MISSING_NAME)
    try:
        kind = AssetKind(str(entry.get("kind")))
    except ValueError as exc:
        raise TransformInputResolutionError(_MSG_UNSUPPORTED_QUERY_KIND) from exc
    if kind != AssetKind.DOCUMENT:
        raise TransformInputResolutionError(_MSG_UNSUPPORTED_QUERY_KIND)

    docs = _resolve_document_query(session, transform.project_id, entry, row_cap=row_cap)
    assets = _document_query_lineage_assets(session, transform.project_id, entry, docs)
    return ResolvedTransformInput(
        name=name,
        kind=kind,
        dataframe=_documents_dataframe(session, docs),
        input_assets=assets,
        source_entry=entry,
    )


def _document_query_lineage_assets(
    session: Session,
    project_id: uuid.UUID,
    entry: dict[str, Any],
    docs: list[Document],
) -> list[ResolvedInputAsset]:
    assets: list[ResolvedInputAsset] = []
    connector_id = _connector_id_from_where(entry)
    if connector_id is not None:
        connector = session.get(ConnectorConfig, connector_id)
        if connector is not None and connector.project_id == project_id:
            assets.append(
                ResolvedInputAsset(
                    kind=AssetKind.CONNECTOR,
                    id=connector.id,
                    metadata={"source": "transform_input_query"},
                )
            )
    assets.extend(
        _document_input_assets(
            session,
            project_id,
            docs,
            source="transform_input_query",
            existing_connector_ids={
                asset.id for asset in assets if asset.kind == AssetKind.CONNECTOR
            },
        )
    )
    return assets


def _document_input_assets(
    session: Session,
    project_id: uuid.UUID,
    docs: list[Document],
    *,
    source: str,
    existing_connector_ids: set[uuid.UUID] | None = None,
) -> list[ResolvedInputAsset]:
    assets: list[ResolvedInputAsset] = []
    seen_connectors: set[uuid.UUID] = set(existing_connector_ids or set())
    seen_docs: set[uuid.UUID] = set()
    connector_ids = {
        doc.connector_config_id
        for doc in docs
        if doc.connector_config_id is not None and doc.project_id == project_id
    }
    if connector_ids:
        connectors = session.exec(
            select(ConnectorConfig).where(
                ConnectorConfig.project_id == project_id,
                col(ConnectorConfig.id).in_(connector_ids),
            )
        ).all()
        for connector in connectors:
            if connector.id in seen_connectors:
                continue
            seen_connectors.add(connector.id)
            assets.append(
                ResolvedInputAsset(
                    kind=AssetKind.CONNECTOR,
                    id=connector.id,
                    metadata={"source": source},
                )
            )

    for doc in docs:
        if doc.id in seen_docs:
            continue
        seen_docs.add(doc.id)
        assets.append(
            ResolvedInputAsset(
                kind=AssetKind.DOCUMENT,
                id=doc.id,
                metadata={"source": source},
            )
        )
    return assets


def _resolve_document_query(
    session: Session,
    project_id: uuid.UUID,
    entry: dict[str, Any],
    *,
    row_cap: int | None,
) -> list[Document]:
    where = _where(entry)
    stmt = select(Document).where(
        Document.project_id == project_id,
        col(Document.deleted_at).is_(None),
        col(Document.archived_at).is_(None),
    )

    ids = _uuid_list(where.get("ids"), field="ids")
    if ids:
        stmt = stmt.where(col(Document.id).in_(ids))

    connector_id = _connector_id_from_where(entry)
    if connector_id is not None:
        connector = session.get(ConnectorConfig, connector_id)
        if connector is None or connector.project_id != project_id:
            raise TransformInputResolutionError(_MSG_INPUT_NOT_FOUND)
        stmt = stmt.where(Document.connector_config_id == connector_id)

    kind = where.get("kind")
    if kind is not None:
        if not isinstance(kind, str) or not kind.strip():
            raise TransformInputResolutionError(
                "document query where.kind must be a non-empty string"
            )
        stmt = stmt.where(Document.kind == kind.strip())

    status = where.get("processing_status")
    if status is not None:
        if not isinstance(status, str) or not status.strip():
            raise TransformInputResolutionError(
                "document query where.processing_status must be a non-empty string"
            )
        stmt = stmt.where(Document.processing_status == status.strip())

    metadata = where.get("metadata")
    if metadata is not None:
        if not isinstance(metadata, dict):
            raise TransformInputResolutionError("document query where.metadata must be an object")
        metadata_column = getattr(Document, "__table__").c["metadata"]
        stmt = stmt.where(metadata_column.contains(metadata))

    effective_cap = _row_cap(entry, row_cap)
    count_stmt = select(func.count()).select_from(stmt.subquery())
    total = int(session.exec(count_stmt).one())
    if effective_cap is not None and total > effective_cap:
        raise TransformInputResolutionError(
            f"document query matched {total} rows, above input cap {effective_cap}"
        )

    stmt = stmt.order_by(col(Document.created_at), col(Document.id))
    if effective_cap is not None:
        stmt = stmt.limit(effective_cap)
    return list(session.exec(stmt).all())


def _documents_dataframe(session: Session, docs: list[Document]):
    import pandas as pd

    doc_ids = [doc.id for doc in docs]
    text_by_doc = _document_text_by_id(session, doc_ids)
    rows: list[dict[str, Any]] = []
    for doc in docs:
        connector_id = str(doc.connector_config_id) if doc.connector_config_id else None
        metadata = doc.extra_metadata or {}
        metadata_json = json.dumps(metadata, sort_keys=True, default=str)
        rows.append(
            {
                "id": str(doc.id),
                "document_id": str(doc.id),
                "title": doc.title,
                "source_path": doc.source_path,
                "mime_type": doc.mime_type,
                "kind": doc.kind,
                "connector_id": connector_id,
                "connector_config_id": connector_id,
                "processing_status": doc.processing_status,
                "chunk_count": doc.chunk_count,
                "content": text_by_doc.get(doc.id, ""),
                "text": text_by_doc.get(doc.id, ""),
                "metadata": metadata_json,
                "metadata_json": metadata_json,
                "created_at": doc.created_at,
                "updated_at": doc.updated_at,
            }
        )
    return pd.DataFrame(rows, columns=_DOCUMENT_INPUT_COLUMNS)


def _document_text_by_id(session: Session, doc_ids: list[uuid.UUID]) -> dict[uuid.UUID, str]:
    if not doc_ids:
        return {}
    chunks = session.exec(
        select(DocumentChunk)
        .where(col(DocumentChunk.document_id).in_(doc_ids))
        .order_by(col(DocumentChunk.document_id), col(DocumentChunk.chunk_index))
    ).all()
    out: dict[uuid.UUID, list[str]] = {doc_id: [] for doc_id in doc_ids}
    for chunk in chunks:
        out.setdefault(chunk.document_id, []).append(chunk.content)
    return {doc_id: "".join(parts) for doc_id, parts in out.items()}


def _where(entry: dict[str, Any]) -> dict[str, Any]:
    where = entry.get("where")
    if where is None:
        where = entry.get("query") or {}
    if not isinstance(where, dict):
        raise TransformInputResolutionError("query-backed input where must be an object")
    return where


def _connector_id_from_where(entry: dict[str, Any]) -> uuid.UUID | None:
    where = _where(entry)
    raw = where.get("connector_id") or where.get("connector_config_id")
    if raw is None:
        return None
    try:
        return uuid.UUID(str(raw))
    except (TypeError, ValueError) as exc:
        raise TransformInputResolutionError(
            "document query where.connector_id must be a valid UUID"
        ) from exc


def _uuid_list(value: Any, *, field: str) -> list[uuid.UUID]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise TransformInputResolutionError(f"document query where.{field} must be an array")
    out: list[uuid.UUID] = []
    for item in value:
        try:
            out.append(uuid.UUID(str(item)))
        except (TypeError, ValueError) as exc:
            raise TransformInputResolutionError(
                f"document query where.{field} must contain valid UUIDs"
            ) from exc
    return out


def _row_cap(entry: dict[str, Any], default: int | None) -> int | None:
    raw = entry.get("limit")
    if raw is None:
        return default
    if not isinstance(raw, int) or raw < 1:
        raise TransformInputResolutionError("query-backed input limit must be a positive integer")
    if default is None:
        return raw
    return min(raw, default)


def _asset_in_project(
    session: Session,
    kind: AssetKind,
    asset_id: uuid.UUID,
    project_id: uuid.UUID,
) -> bool:
    info = get_kind(kind)
    asset = session.get(info.model_loader(), asset_id)
    if asset is None:
        return False
    if not info.is_project_scoped:
        return True
    return getattr(asset, "project_id", None) == project_id


__all__ = [
    "ResolvedInputAsset",
    "ResolvedTransformInput",
    "TransformInputResolutionError",
    "is_query_input",
    "query_connector_id_for_entry",
    "resolve_transform_inputs",
    "resolved_lineage_assets",
    "validate_input_name",
]
