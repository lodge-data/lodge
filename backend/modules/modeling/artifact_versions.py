"""Record a model version from a staged code bundle.

A video events model's operator uploads the code bundle (code plus weights, with
``lodge-model.json`` at the root) as a project file; registration stages it (inspects the
archive and copies the exact bytes into the model's artifact location, see
``bundle_staging``) and records a ``candidate`` version. The same path serves a bundle a
runner trained and one the model editor built. A candidate can be evaluated, but it runs
batch predictions only after a person with release authority approves it.
"""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import Callable

from sqlalchemy import text
from sqlmodel import Session, col, select

from backend.models.assets.edges import EMITTER_KIND_USER_DIRECT, EmitterEnvelope
from backend.models.modeling.lifecycle import (
    ModelAsset,
    ModelRun,
    ModelVersion,
    ModelVersionSource,
    ModelVersionState,
)
from backend.modules.assets import AssetKind
from backend.modules.events import build_domain_event, publish_and_persist
from backend.modules.lineage import record_edge
from backend.modules.modeling.bundle_staging import BundleSource, StagedBundle, stage_bundle
from backend.modules.modeling.cards import create_version_card
from backend.modules.modeling.errors import ModelAdmissionError
from backend.modules.object_storage import ObjectStorageError, get_object_storage
from backend.modules.object_storage.transaction_writes import track_transaction_writes

#: An abandoned transfer must not hold a pooled connection idle forever; this is
#: comfortably longer than storing a bundle at the size cap.
_TRANSFER_IDLE_TIMEOUT = "2h"


def _next_version(session: Session, model: ModelAsset) -> int:
    session.exec(select(ModelAsset).where(ModelAsset.id == model.id).with_for_update()).one()
    latest = session.exec(
        select(ModelVersion.version)
        .where(
            ModelVersion.model_id == model.id,
            ModelVersion.project_branch_id == model.project_branch_id,
        )
        .order_by(col(ModelVersion.version).desc())
        .limit(1)
    ).first()
    return (latest or 0) + 1


def _existing_version(session: Session, model: ModelAsset, sha256: str) -> ModelVersion | None:
    return session.exec(
        select(ModelVersion).where(
            ModelVersion.model_id == model.id,
            ModelVersion.project_branch_id == model.project_branch_id,
            ModelVersion.artifact_sha256 == sha256,
            ModelVersion.state != ModelVersionState.RETIRED.value,
        )
    ).first()


def own_staged_objects(session: Session, staged: StagedBundle) -> None:
    """Remove the objects ``staged`` stored if the session's transaction rolls back.

    Call it as soon as the recording transaction has begun, before any check that may refuse
    the version (bind the storage scope).
    """

    track_transaction_writes(session, staged.created_keys)


def _require_stored(staged: StagedBundle) -> None:
    """Refuse a version whose staged objects are no longer in storage."""

    storage = get_object_storage()
    try:
        present = storage.exists(staged.artifact_key) and storage.exists(staged.manifest_key)
    except ObjectStorageError as exc:
        raise _storage_unavailable() from exc
    if not present:
        raise _storage_unavailable()


def _storage_unavailable() -> ModelAdmissionError:
    return ModelAdmissionError(
        "bundle_storage_unavailable",
        "The bundle's stored bytes could not be found. No version was created.",
        status_code=503,
    )


def record_bundle_version(
    session: Session,
    *,
    model: ModelAsset,
    staged: StagedBundle,
    actor_id: uuid.UUID,
    training_run: ModelRun | None = None,
    metrics: dict[str, float] | None = None,
    lineage: Callable[[ModelVersion], None] | None = None,
) -> ModelVersion:
    """Record a staged bundle as the model's next version (not committed).

    Takes the model row lock only now, after the bytes are stored, so the lock is held for
    the few statements that number and insert the version. The caller binds the storage scope.
    """

    source = staged.source
    next_version = _next_version(session, model)
    duplicate = _existing_version(session, model, staged.sha256)
    if duplicate is not None:
        raise ModelAdmissionError(
            "bundle_already_registered",
            f"This exact bundle is already version {duplicate.version}",
            status_code=409,
        )
    _require_stored(staged)
    inspection = staged.inspection
    manifest = inspection.manifest
    version = ModelVersion(
        tenant_id=model.tenant_id,
        project_id=model.project_id,
        project_branch_id=model.project_branch_id,
        model_id=model.id,
        version=next_version,
        state=ModelVersionState.CANDIDATE.value,
        runtime_kind="approved_custom",
        source_kind=(
            ModelVersionSource.TRAINING_RUN.value
            if training_run is not None
            else ModelVersionSource.UPLOADED_ARTIFACT.value
        ),
        training_run_id=training_run.id if training_run is not None else None,
        artifact_key=staged.artifact_key,
        artifact_sha256=staged.sha256,
        artifact_size_bytes=staged.size,
        manifest_key=staged.manifest_key,
        manifest_sha256=hashlib.sha256(inspection.manifest_bytes).hexdigest(),
        input_schema={"inputs": dict(manifest.inputs), "run_kinds": manifest.run_kinds},
        output_schema={
            "outputs": {name: out.model_dump() for name, out in manifest.outputs.items()}
        },
        metrics_summary=dict(metrics or {}),
        training_summary={
            "bundle": {
                **source.origin,
                "format": inspection.format,
                "filename": source.filename,
                "entrypoint": list(manifest.entrypoint),
                "entrypoints": dict(manifest.entrypoints),
                "member_count": inspection.member_count,
                "extracted_bytes": inspection.extracted_bytes,
            }
        },
        created_by=actor_id,
    )
    session.add(version)
    session.flush()
    from backend.modules.modeling.snapshot_access import capture_version

    sources = [{"asset_kind": "model", "asset_id": str(model.id)}]
    if source.origin.get("source_file_id"):
        sources.append({"asset_kind": "file", "asset_id": source.origin["source_file_id"]})
    base = source.origin.get("base_version_id") or source.origin.get("source_version_id")
    capture_version(
        session, version, sources=sources, parents=[{"kind": "version", "id": base}] if base else []
    )
    create_version_card(
        session,
        model=model,
        version=version,
        actor_id=actor_id,
        documentation_markdown=inspection.card_markdown,
    )
    if lineage is not None:
        lineage(version)
    publish_and_persist(
        session,
        build_domain_event(
            "model.version.registered",
            actor_id=actor_id,
            asset_kind="model",
            asset_id=model.id,
            project_id=model.project_id,
            tenant_id=model.tenant_id,
            payload={
                "model_version_id": str(version.id),
                "version": version.version,
                "source_kind": version.source_kind,
                "origin": source.origin,
                "artifact_sha256": staged.sha256,
                "artifact_size_bytes": staged.size,
            },
        ),
    )
    return version


def register_bundle_version(
    session: Session,
    *,
    model: ModelAsset,
    source: BundleSource,
    actor_id: uuid.UUID,
    training_run: ModelRun | None = None,
    metrics: dict[str, float] | None = None,
    lineage: Callable[[ModelVersion], None] | None = None,
) -> ModelVersion:
    """Stage and record a bundle for a worker already inside a transaction (not committed).

    The caller binds the storage scope. Its open transaction idles while the bundle is
    transferred, so the server's idle-in-transaction limit is widened for that transaction.
    ``training_run`` marks a version the runner trained: it becomes a ``training_run``
    version that approval judges on an independent evaluation.
    """

    if session.in_transaction():
        session.execute(
            text(f"SET LOCAL idle_in_transaction_session_timeout = '{_TRANSFER_IDLE_TIMEOUT}'")
        )
    staged = stage_bundle(model, source)
    own_staged_objects(session, staged)
    return record_bundle_version(
        session,
        model=model,
        staged=staged,
        actor_id=actor_id,
        training_run=training_run,
        metrics=metrics,
        lineage=lineage,
    )


def record_file_lineage(
    session: Session, *, model: ModelAsset, file_id: uuid.UUID, actor_id: uuid.UUID
) -> Callable[[ModelVersion], None]:
    """The lineage callback recording that a version derives from a project file."""

    def lineage(version: ModelVersion) -> None:
        record_edge(
            session,
            upstream_kind=AssetKind.FILE,
            upstream_id=file_id,
            downstream_kind=AssetKind.MODEL,
            downstream_id=model.id,
            edge_type="derived_from",
            edge_metadata={
                "source": "model_lifecycle",
                "model_version_id": str(version.id),
                "artifact_sha256": version.artifact_sha256,
            },
            tenant_id=model.tenant_id,
            emitter=EmitterEnvelope(
                emitter_kind=EMITTER_KIND_USER_DIRECT,
                user_id=actor_id,
                tool_name="model_lifecycle.uploaded_artifact",
            ),
        )

    return lineage


__all__ = [
    "BundleSource",
    "own_staged_objects",
    "record_bundle_version",
    "record_file_lineage",
    "register_bundle_version",
]
