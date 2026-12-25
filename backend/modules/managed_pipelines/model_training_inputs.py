"""Resolve and check what a ``model_train`` step trains: the model, its source code, and data.

Training runs the source version's code on a runner, so the step holds the pipeline's actor to the
checks the model-runs API applies before every run it starts (``check_may_start``).
"""

from __future__ import annotations

import hashlib
import uuid

import numpy as np
import pandas as pd
from fastapi import HTTPException
from sqlmodel import Session, col, select

from backend.core.tables.ingestion.column_schema import is_internal_column
from backend.core.tables.transactions.reads import read_transaction_rows
from backend.models.modeling.lifecycle import ModelAsset, ModelVersion
from backend.models.modeling.lifecycle_enums import ModelVersionState
from backend.models.pipelines import ManagedPipelineDefinition
from backend.models.pipelines.runs import ManagedPipelineRunNode
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.transactions import TRANSACTION_TYPE_SNAPSHOT, DataTableTransaction
from backend.modules.managed_pipelines.model_step_common import (
    actor_principal,
    parse_uuid,
    scoped_table,
)
from backend.modules.managed_pipelines.nodes.model_training import (
    EVALUATION_DATASET_ROLE,
    TRAINING_DATASET_ROLE,
)
from backend.modules.managed_pipelines.runs.assets import output_assets
from backend.modules.managed_pipelines.service import (
    ManagedPipelineValidationError,
)
from backend.modules.modeling.contracts import ModelRunCreate


def check_may_start(
    session: Session,
    *,
    project: Project,
    model: ModelAsset,
    actor_id: uuid.UUID,
    body: ModelRunCreate,
    definition_id: uuid.UUID | None = None,
) -> None:
    """The checks the runs API makes before admitting ``body``, made as the pipeline's actor.

    ``model.train`` on the model's project, the project's research and export policies, and the
    release capability before running a version nobody approved (``verify_model_run_policies``).

    Training writes a new version of the model, so a model whose editors exclude the actor is
    trained only by a pipeline the actor cannot change either: running protected work that
    its editors built is use. A pipeline the actor can change is their own design, and it
    trains a protected model only when they may edit that model.
    """
    from backend.api.modeling.run_input_access import verify_model_run_policies
    from backend.core.auth.asset_capability import verify_project_capability

    user = actor_principal(session, project, actor_id)
    try:
        verify_project_capability(session, project.id, user, "model.train")
        verify_model_run_policies(session, model=model, body=body, user=user)
        if definition_id is not None and not _may_train_model(session, model, definition_id):
            raise HTTPException(status_code=404, detail="only this model's editors can train it")
    except HTTPException as exc:
        raise ManagedPipelineValidationError(
            f"the pipeline's actor may not start this {body.run_kind} run: {exc.detail}"
        ) from exc


def _may_train_model(session: Session, model: ModelAsset, definition_id: uuid.UUID) -> bool:
    """The actor may edit the model, or runs a pipeline they cannot change either."""
    from backend.core.auth.asset_capability import assets_write_denied
    from backend.modules.assets import AssetKind
    from backend.modules.managed_pipelines.definitions.edit_access import definition_edit_denied

    if not assets_write_denied(session, model.project_id, AssetKind.MODEL, [model.id]):
        return True
    definition = session.get(ManagedPipelineDefinition, definition_id)
    return definition is not None and definition_edit_denied(session, definition)


def resolve_model(session: Session, *, project: Project, config: dict) -> ModelAsset:
    model = session.get(ModelAsset, parse_uuid(config.get("model_id"), "model_id"))
    if model is None or model.project_id != project.id or model.archived_at is not None:
        raise ManagedPipelineValidationError("model is missing or out of scope")
    return model


def resolve_source_version(session: Session, *, model: ModelAsset, config: dict) -> ModelVersion:
    raw = config.get("source_model_version_id")
    if raw not in (None, ""):
        version = session.get(ModelVersion, parse_uuid(raw, "source_model_version_id"))
        if (
            version is None
            or version.model_id != model.id
            or version.project_branch_id != model.project_branch_id
            or version.state == ModelVersionState.RETIRED.value
        ):
            raise ManagedPipelineValidationError("source model version is missing or retired")
        return version
    version = session.exec(
        select(ModelVersion)
        .where(
            ModelVersion.model_id == model.id,
            ModelVersion.project_branch_id == model.project_branch_id,
            ModelVersion.state == ModelVersionState.APPROVED.value,
        )
        .order_by(col(ModelVersion.version).desc())
        .limit(1)
    ).first()
    if version is None:
        raise ManagedPipelineValidationError(
            "the model has no approved version to train from; approve one or choose a version"
        )
    return version


def _upstream_table_id(
    run_nodes: dict[str, ManagedPipelineRunNode],
    upstream_key: object,
    *,
    role: str,
    sole_table_fallback: bool,
) -> str | None:
    """The upstream step's table carrying ``role``, or its only table when that is allowed."""

    if upstream_key in (None, ""):
        return None
    if not isinstance(upstream_key, str):
        raise ManagedPipelineValidationError("upstream_node_key must be a string")
    tables = output_assets(run_nodes, upstream_key, asset_kind="datatable")
    with_role = [asset for asset in tables if asset.get("role") == role]
    if len(with_role) > 1:
        raise ManagedPipelineValidationError(
            f"upstream step {upstream_key!r} produced {len(with_role)} tables with role {role!r}"
        )
    if with_role:
        return str(with_role[0]["asset_id"])
    if sole_table_fallback and len(tables) == 1 and not tables[0].get("role"):
        return str(tables[0]["asset_id"])
    return None


def resolve_dataset_tables(
    session: Session,
    *,
    project: Project,
    config: dict,
    run_nodes: dict[str, ManagedPipelineRunNode],
    branch_id: uuid.UUID | None,
) -> tuple[DataTable, DataTable | None]:
    upstream_key = config.get("upstream_node_key")
    training_id = config.get("training_datatable_id") or _upstream_table_id(
        run_nodes, upstream_key, role=TRAINING_DATASET_ROLE, sole_table_fallback=True
    )
    if training_id in (None, ""):
        raise ManagedPipelineValidationError(
            "model_train has no training table: choose one, or have the previous step "
            f"produce a table with role {TRAINING_DATASET_ROLE!r}"
        )
    training = scoped_table(
        session,
        project=project,
        raw_id=training_id,
        field="training",
        project_branch_id=branch_id,
        label="model_train",
    )
    evaluation_id = config.get("evaluation_datatable_id") or _upstream_table_id(
        run_nodes, upstream_key, role=EVALUATION_DATASET_ROLE, sole_table_fallback=False
    )
    if evaluation_id in (None, ""):
        return training, None
    evaluation = scoped_table(
        session,
        project=project,
        raw_id=evaluation_id,
        field="held-out",
        project_branch_id=branch_id,
        label="model_train",
    )
    if evaluation.id == training.id:
        raise ManagedPipelineValidationError(
            "the held-out table must be a different table from the training table"
        )
    return training, evaluation


#: Tables larger than this are identified by transaction, not read into the worker to digest.
DIGEST_ROW_LIMIT = 1_000_000


def table_content_digest(session: Session, table: DataTable) -> str:
    """A digest of a table's committed rows, independent of row order and Lodge row ids.

    Only a snapshot transaction holds every row in its own blob, and the digest reads the
    rows into the pipeline worker, so a table over ``DIGEST_ROW_LIMIT`` rows, or whose live
    transaction is an append or upsert, is identified by that transaction instead. A change is
    never mistaken for unchanged data; at worst identical rows in a new transaction retrain.
    """

    transaction = session.get(DataTableTransaction, table.live_transaction_id)
    if (
        transaction is None
        or transaction.transaction_type != TRANSACTION_TYPE_SNAPSHOT
        or table.row_count is None
        or table.row_count > DIGEST_ROW_LIMIT
    ):
        return f"transaction:{table.live_transaction_id}"
    frame = read_transaction_rows(session, transaction.id)
    columns = sorted(name for name in frame.columns if not is_internal_column(str(name)))
    frame = frame[columns]
    row_hashes = np.sort(pd.util.hash_pandas_object(frame, index=False).to_numpy(dtype=np.uint64))
    digest = hashlib.sha256()
    digest.update("\x1f".join(map(str, columns)).encode())
    digest.update(row_hashes.astype("<u8").tobytes())
    return f"rows:{len(frame)}:{digest.hexdigest()}"
