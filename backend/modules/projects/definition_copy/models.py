"""Copy a template's models and the trained versions its pipelines run.

A copied ``model_predict`` step names its model version by id, so the copy
carries every model of the template and each version a copied pipeline step
names. A version is copied as it was trained: its artifact, manifest and
environment lock bytes are copied into the copy's storage under the copied
model, unchanged (the artifact's byte count is checked), and the copy is
approved because the template's version was. It is recorded as a
``managed_import`` (an artifact brought in from outside the copy, with no
training run of its own), and its model card starts as a draft that says
where it came from. Each model a copied step runs gets the template model's
compute under a small cap (``model_compute``).

A version a pipeline names that is not approved, is retired, or belongs to a
model the copy does not carry refuses the copy, because the copied step
could never run it.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlmodel import Session, col, select

from backend.core.auth.confined_user import project_user_principal
from backend.core.auth.database_principal import database_principal
from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_visibility import main_owned_clause
from backend.models.access.users import User
from backend.models.modeling.lifecycle import ModelAsset, ModelVersion
from backend.models.modeling.lifecycle_enums import ModelVersionSource, ModelVersionState
from backend.models.projects.projects import Project
from backend.modules.library.transfers.blob_stream import copy_blob
from backend.modules.modeling.cards import create_version_card
from backend.modules.modeling.snapshot_access import capture_version
from backend.modules.object_storage.tenant_scoped import project_storage_scope
from backend.modules.projects.definition_copy.errors import DefinitionCopyError
from backend.modules.projects.definition_copy.ids import IdMap
from backend.modules.projects.definition_copy.model_compute import provision_model_compute
from backend.modules.projects.definition_copy.report import CopyReport
from backend.modules.projects.definition_copy.template import Asset, Template

#: The node config key a pipeline step names a model version by.
MODEL_VERSION_KEY = "model_version_id"


def read_models(session: Session, project_id: uuid.UUID) -> list[Asset]:
    """Every non-archived model of the template, as a definition."""
    rows = session.exec(
        select(ModelAsset)
        .where(ModelAsset.project_id == project_id)
        .where(main_owned_clause(ModelAsset.project_branch_id))
        .where(col(ModelAsset.archived_at).is_(None))
        .order_by(col(ModelAsset.name))
    ).all()
    return [
        Asset(
            "model",
            row.id,
            row.name,
            {
                "name": row.name,
                "description": row.description,
                "task_type": row.task_type,
                "target_column": row.target_column,
                "entity_key_column": row.entity_key_column,
                "event_time_column": row.event_time_column,
                "input_schema": row.input_schema,
                "output_schema": row.output_schema,
                "training_spec": row.training_spec,
                "release_policy": row.release_policy,
            },
        )
        for row in rows
    ]


def read_model_versions(
    session: Session, pipelines: list[Asset], models: list[Asset]
) -> list[Asset]:
    """The trained versions the copied pipelines' steps name, as plain data."""
    named = sorted(
        {
            uuid.UUID(str(node["config"][MODEL_VERSION_KEY]))
            for pipeline in pipelines
            for node in pipeline.payload["nodes"]
            if (node["config"] or {}).get(MODEL_VERSION_KEY)
        }
    )
    model_ids = {model.source_id for model in models}
    assets = []
    for version_id in named:
        row = session.get(ModelVersion, version_id)
        if row is None or row.model_id not in model_ids:
            raise DefinitionCopyError(
                f"A pipeline step runs model version {version_id}, which is not a version of "
                "a model in the template."
            )
        if row.state != ModelVersionState.APPROVED.value or row.retired_at is not None:
            raise DefinitionCopyError(
                f"A pipeline step runs model version {row.version}, which is not approved, so "
                "the copied step could never run it. Approve or replace it in the template."
            )
        if row.environment_lock_key is None or row.environment_lock_sha256 is None:
            raise DefinitionCopyError(
                f"Model version {row.version} has no environment lock, so its copy cannot be "
                "run. Retrain it in the template."
            )
        assets.append(
            Asset(
                "model version",
                row.id,
                f"version {row.version}",
                {
                    "model_id": str(row.model_id),
                    "version": row.version,
                    "runtime_kind": row.runtime_kind,
                    "input_schema": row.input_schema,
                    "output_schema": row.output_schema,
                    "metrics_summary": row.metrics_summary,
                },
            )
        )
    return assets


def copy_models(
    session: Session,
    *,
    template: Template,
    ids: IdMap,
    source: Project,
    target: Project,
    actor_id: uuid.UUID | None,
    report: CopyReport,
) -> None:
    """Create each model, then each named version with its artifact bytes."""
    if not template.models:
        return
    owner = session.get(User, actor_id) if actor_id is not None else None
    if actor_id is None or owner is None:
        raise DefinitionCopyError("A model is copied only on behalf of a person, who owns it.")
    for asset in template.models:
        payload = ids.remap(asset.payload, where=f"Model {asset.label!r}")
        session.add(
            ModelAsset(
                id=ids.created[asset.source_id],
                tenant_id=target.tenant_id,
                project_id=target.id,
                project_branch_id=None,
                created_by=actor_id,
                updated_by=actor_id,
                **payload,
            )
        )
        report.count("models")
    session.flush()
    for asset in template.model_versions:
        _copy_version(session, asset=asset, ids=ids, source=source, target=target, owner=owner)
        report.count("model_versions")
    # Each model a copied step runs gets the compute its template model runs on.
    for template_model_id in sorted(
        {uuid.UUID(asset.payload["model_id"]) for asset in template.model_versions}
    ):
        provision_model_compute(
            session,
            template_model_id=template_model_id,
            copied_model_id=ids.created[template_model_id],
            source=source,
            target=target,
            actor_id=actor_id,
        )


def _copy_version(
    session: Session,
    *,
    asset: Asset,
    ids: IdMap,
    source: Project,
    target: Project,
    owner: User,
) -> None:
    actor_id = owner.id
    payload = ids.remap(asset.payload, where=f"Model {asset.label}")
    with tenant_scope(source.tenant_id):
        original = session.get(ModelVersion, asset.source_id)
    if original is None:
        raise LookupError(f"Template model version {asset.source_id} no longer exists.")
    model_id = uuid.UUID(payload["model_id"])
    lock_key, lock_sha256 = original.environment_lock_key, original.environment_lock_sha256
    if lock_key is None or lock_sha256 is None:
        raise DefinitionCopyError(
            f"Model version {original.version} has no environment lock, so its copy cannot be "
            "run. Retrain it in the template."
        )

    def copied(key: str, folder: str, sha256: str, expected_size: int | None = None) -> str:
        return _copy_object(
            session, source, target, key, model_id, folder, sha256, expected_size=expected_size
        )

    artifact_key = copied(
        original.artifact_key,
        "artifacts",
        original.artifact_sha256,
        expected_size=original.artifact_size_bytes,
    )
    manifest_key = copied(original.manifest_key, "manifests", original.manifest_sha256)
    environment_lock_key = copied(lock_key, "environments", lock_sha256)
    now = datetime.now(timezone.utc)
    version = ModelVersion(
        id=ids.created[asset.source_id],
        tenant_id=target.tenant_id,
        project_id=target.id,
        project_branch_id=None,
        model_id=model_id,
        version=payload["version"],
        state=ModelVersionState.APPROVED.value,
        runtime_kind=payload["runtime_kind"],
        source_kind=ModelVersionSource.MANAGED_IMPORT.value,
        artifact_sha256=original.artifact_sha256,
        artifact_size_bytes=original.artifact_size_bytes,
        manifest_sha256=original.manifest_sha256,
        environment_lock_sha256=original.environment_lock_sha256,
        input_schema=payload["input_schema"],
        output_schema=payload["output_schema"],
        metrics_summary=payload["metrics_summary"],
        training_summary={"template_copy": {"version": payload["version"]}},
        created_by=actor_id,
        approved_by=actor_id,
        approved_at=now,
        artifact_key=artifact_key,
        manifest_key=manifest_key,
        environment_lock_key=environment_lock_key,
    )
    session.add(version)
    session.flush()
    model = session.get(ModelAsset, model_id)
    if model is None:
        raise LookupError(f"Copied model {model_id} was not created.")
    # The version's access evidence is captured as the person who owns it, the
    # way registering any version is, whether a worker or a request copies it.
    with principal_scope(database_principal(project_user_principal(owner, target))):
        capture_version(
            session, version, sources=[{"asset_kind": "model", "asset_id": str(model_id)}]
        )
    create_version_card(
        session,
        model=model,
        version=version,
        actor_id=actor_id,
        documentation_markdown=(
            f"Copied from version {payload['version']} of this model in the use case template. "
            "It was trained there; its artifact is unchanged."
        ),
    )


def _copy_object(
    session: Session,
    source: Project,
    target: Project,
    source_key: str,
    model_id: uuid.UUID,
    folder: str,
    sha256: str,
    *,
    expected_size: int | None = None,
) -> str:
    """Copy one model object under the copied model, named by its content hash."""
    extension = source_key.rsplit(".", 1)[-1] if "." in source_key.rsplit("/", 1)[-1] else "bin"
    target_key = f"models/{model_id}/{folder}/{sha256}.{extension}"
    written = copy_blob(
        session,
        source_key,
        target_key,
        "application/octet-stream",
        _no_checkpoint,
        source_scope=project_storage_scope(source.tenant_id, source.id),
        target_scope=project_storage_scope(target.tenant_id, target.id),
    )
    if expected_size is not None and written != expected_size:
        raise DefinitionCopyError(
            f"Model object {source_key!r} copied {written} bytes, not {expected_size}."
        )
    return target_key


def _no_checkpoint() -> None:
    """A template copy runs to completion; there is no cancellation to observe."""


__all__ = ["MODEL_VERSION_KEY", "copy_models", "read_model_versions", "read_models"]
