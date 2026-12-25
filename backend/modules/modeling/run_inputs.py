"""Resolve a run's input bindings to exact, immutable identities.

The API never accepts a caller-authored dataset hash or storage path. A table
binding resolves to an existing Lodge transaction; a video binding resolves to
a project video whose file bytes the caller was already authorized to read. The
resolved bindings are recorded in the run's immutable spec.

Table bindings keep the shape every Azure ML run has always recorded (no
``kind`` key means a table). Video and context bindings carry ``kind``.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from sqlmodel import Session

from backend.config import settings
from backend.core.ontology.branch_scope import current_project_branch_id, visible_scoped_row_or_none
from backend.core.ontology.branch_visibility import is_main_owned, is_owned_by
from backend.models.file_asset import FileAsset
from backend.models.modeling.lifecycle import ModelAsset, ModelComputeProfile, ModelVersion
from backend.models.tables.data_tables import DataTable
from backend.models.tables.transactions import TRANSACTION_TYPE_SNAPSHOT, DataTableTransaction
from backend.models.video import VideoAsset
from backend.modules.modeling.bundle_archive import BundleManifest
from backend.modules.modeling.contracts import ModelInputBinding, ModelRunCreate
from backend.modules.modeling.errors import ModelAdmissionError
from backend.modules.object_storage.media_tokens import playable_media_type


@dataclass(frozen=True)
class AuthorizedVideo:
    """A project video and its source file, after the caller's read check."""

    video: VideoAsset
    file: FileAsset


def column_names(schema: list[dict[str, Any]]) -> set[str]:
    return {
        str(column["name"])
        for column in schema
        if isinstance(column, dict) and isinstance(column.get("name"), str)
    }


def resolve_transaction(
    session: Session,
    *,
    project_id: uuid.UUID,
    project_branch_id: uuid.UUID | None,
    table_id: uuid.UUID,
    transaction_id: uuid.UUID,
    allow_inherited: bool = False,
) -> tuple[DataTable, DataTableTransaction]:
    table = session.get(DataTable, table_id)
    transaction = session.get(DataTableTransaction, transaction_id)
    inherited = (
        allow_inherited
        and project_branch_id is not None
        and current_project_branch_id() == project_branch_id
        and table is not None
        and transaction is not None
        and is_main_owned(table, session)
        and is_main_owned(transaction, session)
        and (visible := visible_scoped_row_or_none(session, DataTable, table_id)) is not None
        and visible.id == table.id
    )
    if (
        table is None
        or transaction is None
        or table.project_id != project_id
        or transaction.datatable_id != table.id
        or (
            not inherited
            and (
                not is_owned_by(table, project_branch_id, session)
                or not is_owned_by(transaction, project_branch_id, session)
            )
        )
    ):
        raise ModelAdmissionError(
            "input_not_found", "Model input snapshot not found", status_code=404
        )
    return table, transaction


def logical_row_count(transaction: DataTableTransaction) -> int | None:
    """Full table size at this transaction, or None when the ledger lacks it.

    An append or upsert transaction's ``row_count`` is only its delta; the run
    reads the whole table as of the transaction.
    """

    if transaction.effective_row_count is not None:
        return transaction.effective_row_count
    if transaction.transaction_type == TRANSACTION_TYPE_SNAPSHOT:
        return transaction.row_count
    return None


def _table_binding(
    session: Session,
    *,
    model: ModelAsset,
    binding: ModelInputBinding,
    run_kind: str,
    project_branch_id: uuid.UUID | None,
) -> dict[str, Any]:
    assert binding.table_id is not None and binding.transaction_id is not None
    table, transaction = resolve_transaction(
        session,
        project_id=model.project_id,
        project_branch_id=project_branch_id,
        table_id=binding.table_id,
        transaction_id=binding.transaction_id,
        allow_inherited=True,
    )
    if (
        model.task_type != "video_events"
        and run_kind in {"train", "evaluate"}
        and model.target_column not in column_names(transaction.schema_snapshot)
    ):
        raise ModelAdmissionError(
            "target_column_missing",
            f"Input snapshot does not contain target column {model.target_column!r}",
        )
    resolved: dict[str, Any] = {
        "role": binding.role,
        "table_id": str(table.id),
        "transaction_id": str(transaction.id),
        "storage_format": table.storage_format,
        "storage_reference": transaction.parquet_object_key,
        "iceberg_snapshot_id": transaction.iceberg_snapshot_id,
        "row_count": logical_row_count(transaction),
        "schema": transaction.schema_snapshot,
        "transaction_idempotency_key": transaction.idempotency_key,
    }
    if binding.role == "context" or model.task_type == "video_events":
        resolved = {"kind": "datatable", **resolved, "display_name": table.display_name}
    return resolved


def _video_binding(
    *, model: ModelAsset, binding: ModelInputBinding, videos: dict[uuid.UUID, AuthorizedVideo]
) -> dict[str, Any]:
    assert binding.video_id is not None
    authorized = videos.get(binding.video_id)
    if authorized is None:
        raise ModelAdmissionError("video_not_found", "Video not found", status_code=404)
    video, file_asset = authorized.video, authorized.file
    if (
        video.project_id != model.project_id
        or video.archived_at is not None
        or video.source_file_id != file_asset.id
    ):
        raise ModelAdmissionError("video_not_found", "Video not found", status_code=404)
    content_type = playable_media_type(file_asset.content_type, file_asset.filename)
    if content_type is None or not content_type.startswith("video/"):
        raise ModelAdmissionError(
            "video_not_playable", "The selected file is not a video Lodge can stream"
        )
    return {
        "role": binding.role,
        "kind": "video",
        "video_id": str(video.id),
        "file_id": str(file_asset.id),
        "storage_reference": file_asset.blob_key,
        "content_sha256": file_asset.content_hash,
        "size_bytes": file_asset.size_bytes,
        "content_type": content_type,
        "filename": file_asset.filename,
        "display_name": video.name,
        "duration_seconds": video.duration_seconds,
        "width": video.width,
        "height": video.height,
    }


def _check_declared_inputs(
    session: Session,
    *,
    model: ModelAsset,
    body: ModelRunCreate,
    overlay_manifest: BundleManifest | None,
) -> None:
    """A video events run binds exactly what its bundle declares, for a kind it offers.

    A draft run is judged by the contract of the draft's own ``lodge-model.json``.
    """

    version = (
        session.get(ModelVersion, body.source_model_version_id)
        if body.source_model_version_id is not None
        else None
    )
    declared = (version.input_schema or {}).get("inputs") if version is not None else None
    offered: list[str] = (
        (version.input_schema or {}).get("run_kinds") or ["batch_predict"] if version else []
    )
    if overlay_manifest is not None:
        declared, offered = dict(overlay_manifest.inputs), overlay_manifest.run_kinds
    if not isinstance(declared, dict):
        raise ModelAdmissionError(
            "model_version_inputs_unknown",
            "The selected model version does not declare its inputs",
            status_code=409,
        )
    if body.run_kind not in offered:
        raise ModelAdmissionError(
            "run_kind_unsupported",
            f"This model version does not offer {body.run_kind}. Declare entrypoints."
            f"{body.run_kind} in its lodge-model.json to enable it.",
        )
    for binding in body.inputs:
        expected = declared.get(binding.role)
        if expected is None:
            raise ModelAdmissionError(
                "input_not_declared",
                f"This model version does not take a {binding.role} input",
            )
        if expected != binding.kind:
            raise ModelAdmissionError(
                "input_kind_mismatch",
                f"This model version expects its {binding.role} input to be a {expected}",
            )


def resolve_run_inputs(
    session: Session,
    *,
    model: ModelAsset,
    profile: ModelComputeProfile,
    body: ModelRunCreate,
    project_branch_id: uuid.UUID | None,
    videos: dict[uuid.UUID, AuthorizedVideo],
    overlay_manifest: BundleManifest | None = None,
) -> list[dict[str, Any]]:
    """The run's resolved bindings, after the model and profile accept their kinds."""

    takes_media = any(
        binding.kind == "video" or binding.role == "context" for binding in body.inputs
    )
    if takes_media and model.task_type != "video_events":
        raise ModelAdmissionError(
            "input_kind_unsupported",
            "Videos and context tables are inputs of video events models only",
        )
    if model.task_type == "video_events":
        _check_declared_inputs(session, model=model, body=body, overlay_manifest=overlay_manifest)

    if any(binding.kind == "video" for binding in body.inputs) and profile.provider != (
        "self_hosted"
    ):
        raise ModelAdmissionError(
            "self_hosted_runner_required",
            "Video inputs run only on a self-hosted runner profile",
        )
    if (
        profile.provider == "self_hosted"
        and model.tenant_id is None
        and settings.object_storage_tenant_scoped
    ):
        raise ModelAdmissionError(
            "self_hosted_runner_unavailable",
            "Self-hosted runners serve tenant projects. This project has no tenant.",
            status_code=409,
        )
    return [
        _video_binding(model=model, binding=binding, videos=videos)
        if binding.kind == "video"
        else _table_binding(
            session,
            model=model,
            binding=binding,
            run_kind=body.run_kind,
            project_branch_id=project_branch_id,
        )
        for binding in body.inputs
    ]


__all__ = [
    "AuthorizedVideo",
    "column_names",
    "logical_row_count",
    "resolve_run_inputs",
    "resolve_transaction",
]
