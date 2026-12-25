"""Connector ingestion-job asset/count shaping for managed-pipeline nodes."""

from __future__ import annotations

import logging
import uuid
from typing import Any

from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import current_project_branch_id
from backend.core.tables.storage.tiered_read import TieredReadError, read_rows
from backend.models.connectors.ingestion_jobs import IngestionJob
from backend.models.file_asset import FileAsset
from backend.models.tables.data_tables import DataTable
from backend.modules.assets import AssetKind
from backend.modules.managed_pipelines.node_roles import (
    CONNECTOR_OUTPUT_ROLE,
    CONNECTOR_PASSTHROUGH_DATATABLE_ROLE,
    CONNECTOR_SYNC_JOB_ROLE,
)
from backend.modules.project_branches.copy_on_write import logical_resource_ids_for_branch

logger = logging.getLogger(__name__)


def job_output_assets(
    job: IngestionJob,
    *,
    session: Session | None = None,
    internal_outputs: bool | None = None,
) -> list[dict[str, Any]]:
    assets = [ingestion_job_asset(job.id, job.connector_id)]
    datatable_ids: set[uuid.UUID] = set()
    details = job.result_details or {}
    if internal_outputs is None:
        internal_outputs = _suppress_connector_outputs(details)
    for provider_details in details.values():
        if not isinstance(provider_details, dict):
            continue
        for table in provider_details.get("tables") or []:
            if not isinstance(table, dict) or not table.get("id"):
                continue
            table_id = _coerce_uuid_or_none(table["id"])
            if table_id is None:
                continue
            datatable_ids.add(table_id)
            assets.append(
                _with_internal_output_metadata(
                    {
                    "asset_kind": AssetKind.DATATABLE.value,
                    "asset_id": str(table_id),
                    "role": CONNECTOR_OUTPUT_ROLE,
                    "metadata": {key: value for key, value in table.items() if key not in {"id"}},
                    },
                    internal_outputs=internal_outputs,
                )
            )
        for table in provider_details.get("passthrough_datatables") or []:
            if not isinstance(table, dict) or not table.get("id"):
                continue
            table_id = _coerce_uuid_or_none(table["id"])
            if table_id is None or table_id in datatable_ids:
                continue
            datatable_ids.add(table_id)
            assets.append(
                _with_internal_output_metadata(
                    {
                        "asset_kind": AssetKind.DATATABLE.value,
                        "asset_id": str(table_id),
                        "role": CONNECTOR_PASSTHROUGH_DATATABLE_ROLE,
                        "metadata": {
                            key: value for key, value in table.items() if key not in {"id"}
                        },
                    },
                    internal_outputs=internal_outputs,
                )
            )
    if session is not None and job.connector_id is not None:
        assets.extend(
            _existing_connector_table_assets(
                session,
                job,
                seen_ids=datatable_ids,
                internal_outputs=internal_outputs,
            )
        )
        # Re-surface register-mode FileAssets the connector previously ingested
        # (e.g. an S3 ``.jsonl.gz``). On a deduped re-sync the file is skipped as
        # "unchanged" and never enters ``processed_document_ids``, so without this
        # a downstream operation would receive no input even though the file is
        # already in the project. Mirrors the existing-DataTable re-surface above.
        document_asset_ids = {
            asset["asset_id"]
            for asset in assets
            if asset.get("asset_kind") == AssetKind.FILE.value and asset.get("asset_id")
        }
        assets.extend(
            _existing_connector_file_assets(
                session,
                job,
                seen_ids=document_asset_ids,
                internal_outputs=internal_outputs,
            )
        )
    for document_id in document_ids_from_job_details(details):
        assets.append(
            {
                "asset_kind": AssetKind.DOCUMENT.value,
                "asset_id": str(document_id),
                "role": CONNECTOR_OUTPUT_ROLE,
                **(
                    {
                        "internal_input_only": True,
                        "hidden_from_operator_outputs": True,
                    }
                    if internal_outputs
                    else {}
                ),
            }
        )
    return assets


def _existing_connector_table_assets(
    session: Session,
    job: IngestionJob,
    *,
    seen_ids: set[uuid.UUID],
    internal_outputs: bool,
) -> list[dict[str, Any]]:
    connector_id = job.connector_id
    if connector_id is None:
        return []
    branch_id = current_project_branch_id()
    if branch_id is not None:
        logical_ids = logical_resource_ids_for_branch(
            session, branch_id=branch_id, project_id=job.project_id,
            resource_kind="connector", resource_ids={connector_id},
        )
        connector_id = logical_ids.get(connector_id, connector_id)
    stmt = (
        select(DataTable)
        .where(col(DataTable.connector_config_id) == connector_id)
        .where(col(DataTable.project_id) == job.project_id)
        .where(col(DataTable.archived_at).is_(None))
    )
    if job.tenant_id is None:
        stmt = stmt.where(col(DataTable.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(DataTable.tenant_id) == job.tenant_id)

    assets: list[dict[str, Any]] = []
    for table in session.exec(stmt.order_by(col(DataTable.display_name))).all():
        if table.id in seen_ids:
            continue
        if not _existing_connector_table_is_readable(session, table):
            continue
        seen_ids.add(table.id)
        assets.append(
            _with_internal_output_metadata(
                {
                "asset_kind": AssetKind.DATATABLE.value,
                "asset_id": str(table.id),
                "role": CONNECTOR_OUTPUT_ROLE,
                "metadata": {
                    "display_name": table.display_name,
                    "row_count": table.row_count,
                    "source": "existing_connector_table",
                },
                },
                internal_outputs=internal_outputs,
            )
        )
    return assets


def _existing_connector_file_assets(
    session: Session,
    job: IngestionJob,
    *,
    seen_ids: set[str],
    internal_outputs: bool,
) -> list[dict[str, Any]]:
    """Register-mode FileAssets this connector ingested, for downstream reuse.

    Register-mode files (e.g. an S3 ``.jsonl.gz``) are stored as FileAssets that
    carry ``connector_config_id`` in their ``extra_metadata`` (set by
    GenericFileAssetHandler). A deduped re-sync skips them, so they must be
    re-surfaced here for a downstream operation to read their bytes.
    """
    stmt = (
        select(FileAsset)
        .where(
            col(FileAsset.extra_metadata)["connector_config_id"].astext
            == str(job.connector_id)
        )
        .where(col(FileAsset.project_id) == job.project_id)
        .where(col(FileAsset.archived_at).is_(None))
        .where(col(FileAsset.deleted_at).is_(None))
    )
    if job.tenant_id is None:
        stmt = stmt.where(col(FileAsset.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(FileAsset.tenant_id) == job.tenant_id)

    assets: list[dict[str, Any]] = []
    for file_asset in session.exec(stmt.order_by(col(FileAsset.filename))).all():
        asset_id = str(file_asset.id)
        if asset_id in seen_ids:
            continue
        seen_ids.add(asset_id)
        assets.append(
            _with_internal_output_metadata(
                {
                    "asset_kind": AssetKind.FILE.value,
                    "asset_id": asset_id,
                    "role": CONNECTOR_OUTPUT_ROLE,
                    "metadata": {
                        "display_name": file_asset.name,
                        "filename": file_asset.filename,
                        "content_type": file_asset.content_type,
                        "source": "existing_connector_file",
                    },
                },
                internal_outputs=internal_outputs,
            )
        )
    return assets


def _suppress_connector_outputs(details: dict[str, Any]) -> bool:
    context = details.get("dispatch_context")
    return isinstance(context, dict) and context.get("suppress_connector_outputs") is True


def _with_internal_output_metadata(
    asset: dict[str, Any],
    *,
    internal_outputs: bool,
) -> dict[str, Any]:
    if not internal_outputs:
        return asset
    metadata = asset.get("metadata")
    return {
        **asset,
        "internal_input_only": True,
        "hidden_from_operator_outputs": True,
        "metadata": {
            **(metadata if isinstance(metadata, dict) else {}),
            "internal_input_only": True,
        },
    }


def _existing_connector_table_is_readable(session: Session, table: DataTable) -> bool:
    try:
        read_rows(session, table, limit=1)
    except TieredReadError as exc:
        logger.warning(
            "Skipping unreadable existing connector table %s (%s): %s",
            table.id,
            table.display_name,
            exc,
        )
        return False
    return True


#: Counts a live source reports per window. A running window has none yet, so
#: the previous window's values stay on the node until the new ones arrive.
LIVE_COUNT_KEYS = ("live_window", "live_health")


def carry_live_counts(previous: dict[str, Any] | None, counts: dict[str, Any]) -> dict[str, Any]:
    for key in LIVE_COUNT_KEYS:
        if key not in counts and key in (previous or {}):
            counts[key] = (previous or {})[key]
    return counts


def job_counts(job: IngestionJob) -> dict[str, Any]:
    counts: dict[str, Any] = {
        "total_files": job.total_files,
        "processed_files": job.processed_files,
        "skipped_files": job.skipped_files,
        "failed_files": job.failed_files,
    }
    # A live source reports what its window read and how receiving is going;
    # the canvas shows both on the node.
    for details in (job.result_details or {}).values():
        if isinstance(details, dict) and isinstance(details.get("window"), dict):
            counts["live_window"] = dict(details["window"])
            if isinstance(details.get("health"), dict):
                counts["live_health"] = dict(details["health"])
    return counts


# Keys the ingestion worker writes into ``IngestionJob.result_details`` that
# explain *why* a connector node is sitting in a non-terminal phase. Without
# these on the run node, a connector parked in transient-retry backoff is
# indistinguishable from a hang: callers see RUNNING and an opaque phase
# string, and the actual error stays buried in the job row.
JOB_DIAGNOSTIC_KEYS: tuple[str, ...] = (
    "phase",
    "phase_label",
    "status_message",
    # False while a streaming source is still finding records, so the node
    # shows "N so far" instead of "N of N" between worker progress writes.
    "total_known",
    "provider",
    "provider_status_code",
    "provider_endpoint",
    "provider_retry_attempt",
    "provider_retry_max_attempts",
    "provider_retry_delay_seconds",
    "last_transient_error",
    "transient_retry_attempts",
    "transient_retry_max_attempts",
    "transient_retry_delay_seconds",
    "error_kind",
    "error_terminal",
    "retry_enqueue_failed",
)


def job_diagnostics(job: IngestionJob) -> dict[str, Any]:
    """Return the node-visible explanation fields from a job's result details."""
    details = job.result_details
    if not isinstance(details, dict):
        return {}
    return {key: details[key] for key in JOB_DIAGNOSTIC_KEYS if details.get(key) is not None}


def document_ids_from_job_details(details: dict[str, Any]) -> list[uuid.UUID]:
    """Extract document outputs from connector result_details."""
    candidates: list[Any] = []

    raw_processed = details.get("processed_document_ids")
    if isinstance(raw_processed, list):
        candidates.extend(raw_processed)

    raw_documents = details.get("documents")
    if isinstance(raw_documents, dict):
        for key in ("ids", "document_ids", "processed_document_ids"):
            value = raw_documents.get(key)
            if isinstance(value, list):
                candidates.extend(value)
    elif isinstance(raw_documents, list):
        candidates.extend(raw_documents)

    for provider_details in details.values():
        if not isinstance(provider_details, dict):
            continue
        provider_documents = provider_details.get("documents")
        if isinstance(provider_documents, list):
            candidates.extend(provider_documents)
        elif isinstance(provider_documents, dict):
            for key in ("ids", "document_ids", "processed_document_ids"):
                value = provider_documents.get(key)
                if isinstance(value, list):
                    candidates.extend(value)

    out: list[uuid.UUID] = []
    seen: set[uuid.UUID] = set()
    for item in candidates:
        raw_id = item.get("id") if isinstance(item, dict) else item
        document_id = _coerce_uuid_or_none(raw_id)
        if document_id is None or document_id in seen:
            continue
        seen.add(document_id)
        out.append(document_id)
    return out


def ingestion_job_asset(
    job_id: uuid.UUID,
    connector_id: uuid.UUID | None,
) -> dict[str, Any]:
    return {
        "asset_kind": "ingestion_job",
        "asset_id": str(job_id),
        "role": CONNECTOR_SYNC_JOB_ROLE,
        **({"connector_id": str(connector_id)} if connector_id is not None else {}),
    }


def _coerce_uuid_or_none(value: Any) -> uuid.UUID | None:
    if value is None:
        return None
    if isinstance(value, uuid.UUID):
        return value
    try:
        return uuid.UUID(str(value))
    except (TypeError, ValueError):
        return None
