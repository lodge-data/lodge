"""Archive a model's complete stored history: versions, runs and their child records.

Serving deployments and inference requests are runtime state of a live
endpoint and stay out of archives, like credentials and execution state of
other configured assets.
"""

from __future__ import annotations

import json
import tempfile
import uuid
from collections.abc import Callable, Iterator
from typing import Any

from fastapi import HTTPException
from pydantic import BaseModel
from sqlmodel import Session, col, select

from backend.core.ontology.branch_visibility import is_owned_by, owned_by_clause, owner_of
from backend.models.modeling.cards import ModelCardRevision
from backend.models.modeling.lifecycle import ModelAsset, ModelRelease, ModelRun, ModelVersion
from backend.models.modeling.telemetry import ModelRunTelemetrySample
from backend.models.modeling.tracking import ModelDatasetLink, ModelRunMetric
from backend.modules.assets import AssetKind
from backend.modules.library.transfers.archive_io import ArchiveWriter
from backend.modules.library.transfers.model_access import retain_snapshot
from backend.modules.modeling.contracts import ModelReleaseRead, ModelRunRead, ModelVersionRead
from backend.modules.object_storage.factory import get_object_storage

Admit = Callable[[AssetKind, uuid.UUID], None]
_PAGE = 100


def export_model_history(
    session: Session,
    model: ModelAsset,
    base: str,
    writer: ArchiveWriter,
    admit: Admit,
    snapshots: list[dict],
) -> None:
    """Write every child history under ``base``; ``admit`` checks each referenced asset."""
    for table, name, read in (
        (ModelVersion, "versions", ModelVersionRead),
        (ModelRun, "runs", ModelRunRead),
        (ModelRelease, "releases", ModelReleaseRead),
        (ModelCardRevision, "cards", None),
        (ModelDatasetLink, "datasets", None),
    ):
        _children(session, model, table, f"{base}/{name}", read, writer, admit, snapshots)


def _owned(row: Any, model: ModelAsset) -> bool:
    return (
        row.model_id == model.id
        and row.project_id == model.project_id
        and row.tenant_id == model.tenant_id
        and is_owned_by(row, owner_of(model))
    )


def _children(
    session: Session,
    model: ModelAsset,
    table: Any,
    path: str,
    read: type[BaseModel] | None,
    writer: ArchiveWriter,
    admit: Admit,
    snapshots: list[dict],
) -> None:
    """Keyset-page one child table into ``path.json``; each row's members go under ``path``."""
    after: uuid.UUID | None = None
    with tempfile.SpooledTemporaryFile(max_size=8 * 1024 * 1024) as index:
        while True:
            writer.checkpoint()
            query = select(table).where(
                table.model_id == model.id,
                owned_by_clause(table, owner_of(model, session)),
            )
            if after is not None:
                query = query.where(col(table.id) > after)
            rows = session.exec(query.order_by(col(table.id)).limit(_PAGE)).all()
            if not rows:
                break
            for row in rows:
                writer.checkpoint()
                if not _owned(row, model):
                    raise HTTPException(409, "A model record changed during its export")
                if table is ModelVersion:
                    retain_snapshot(session, "version", row.id, snapshots)
                elif table is ModelRun:
                    retain_snapshot(session, "run", row.id, snapshots)
                elif table is ModelCardRevision:
                    from backend.modules.modeling.card_access import require_card

                    require_card(session, row, operation="export")
                value = (
                    read.model_validate(row).model_dump(mode="json")
                    if read is not None
                    else row.model_dump(mode="json", exclude={"tenant_id"})
                )
                if table is ModelVersion:
                    _version_members(row, f"{path}/{row.id}", writer)
                elif table is ModelRun:
                    _admit_run_inputs(row, admit)
                    _run_members(session, row, f"{path}/{row.id}", writer)
                elif table is ModelDatasetLink:
                    admit(AssetKind.DATATABLE, row.datatable_id)
                index.write(json.dumps(value, ensure_ascii=False).encode() + b"\n")
            after = rows[-1].id
        index.seek(0)
        writer.rows(path + ".json", (json.loads(line) for line in index))


def _version_members(version: ModelVersion, path: str, writer: ArchiveWriter) -> None:
    writer.blob(
        path + "/bundle",
        version.artifact_key,
        expected_sha256=version.artifact_sha256,
        expected_size=version.artifact_size_bytes,
    )
    writer.blob(
        path + "/manifest.json", version.manifest_key, expected_sha256=version.manifest_sha256
    )
    if version.environment_lock_key is not None:
        writer.blob(
            path + "/environment.lock",
            version.environment_lock_key,
            expected_sha256=version.environment_lock_sha256,
        )


def _admit_run_inputs(run: ModelRun, admit: Admit) -> None:
    """A run's stored outputs derive from its inputs, so each input must be readable."""
    for binding in run.input_bindings:
        if binding.get("kind") == "video":
            admit(AssetKind.VIDEO, uuid.UUID(str(binding["video_id"])))
            admit(AssetKind.FILE, uuid.UUID(str(binding["file_id"])))
        elif binding.get("table_id"):
            admit(AssetKind.DATATABLE, uuid.UUID(str(binding["table_id"])))
        else:
            raise HTTPException(409, "A model run's inputs cannot be identified")


def _run_members(session: Session, run: ModelRun, path: str, writer: ArchiveWriter) -> None:
    writer.blob(
        path + "/input-manifest.json",
        run.input_manifest_key,
        expected_sha256=run.input_manifest_sha256,
    )
    if run.result_manifest_key is not None:
        writer.blob(
            path + "/result-manifest.json",
            run.result_manifest_key,
            expected_sha256=run.result_manifest_sha256,
        )
    writer.rows(path + "/metrics.json", _streamed(session, ModelRunMetric, run.id))
    writer.rows(path + "/telemetry.json", _streamed(session, ModelRunTelemetrySample, run.id))
    prefix = run.output_prefix.rstrip("/") + "/"
    for key in sorted(get_object_storage().list(prefix)):
        writer.checkpoint()
        relative = key[len(prefix) :]
        if not key.startswith(prefix) or any(
            part in ("", ".", "..") for part in relative.split("/")
        ):
            raise HTTPException(409, "A model run output has an unsupported name")
        writer.blob(path + "/outputs/" + relative, key)


def _streamed(session: Session, table: Any, run_id: uuid.UUID) -> Iterator[dict[str, Any]]:
    rows = session.exec(
        select(table)
        .where(table.run_id == run_id)
        .order_by(col(table.id))
        .execution_options(stream_results=True, yield_per=500)
    )
    try:
        for row in rows:
            yield row.model_dump(mode="json", exclude={"tenant_id"})
    finally:
        rows.close()
