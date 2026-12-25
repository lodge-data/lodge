"""Transform-node runtime contract for managed-pipeline execution."""

from __future__ import annotations

import uuid
from copy import deepcopy
from datetime import datetime, timezone
from typing import Any, Callable, Optional

from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

import backend.modules.managed_pipelines.events.service as _events
import backend.modules.managed_pipelines.graph.execution as _execution_graph
import backend.modules.managed_pipelines.runs.state as _run_state
import backend.modules.managed_pipelines.runtime.inputs as _runtime_inputs
import backend.modules.managed_pipelines.runtime.transform_incremental as _incremental
from backend.core.ontology.branch_scope import visible_scoped_row_or_none
from backend.core.transforms.errors import (
    TransformAccessRefreshing,
    TransformExecutionError,
)
from backend.core.transforms.execution.python import execute_python_transform
from backend.core.transforms.execution.sql import TransformResult, execute_sql_transform
from backend.core.transforms.incremental import IncrementalInputs
from backend.core.transforms.input_resolution import TransformInputResolutionError
from backend.core.transforms.write_lock import hold_transform_write
from backend.models.assets.edges import EMITTER_KIND_SYSTEM, EmitterEnvelope
from backend.models.assets.provenance_operations import ORIGIN_DETERMINISTIC_SYSTEM
from backend.models.pipelines import ManagedPipelineRun, ManagedPipelineRunNode
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.transforms import Transform, TransformKind
from backend.modules.asset_graph.core.downstream_policy import DOWNSTREAM_POLICY_PIPELINE_DEFERRED
from backend.modules.assets import AssetKind
from backend.modules.managed_pipelines.errors import ManagedPipelineAccessRefreshing
from backend.modules.managed_pipelines.node_roles import TRANSFORM_OUTPUT_ROLE
from backend.modules.managed_pipelines.service import (
    ManagedPipelineConflictError,
    ManagedPipelineValidationError,
    get_pipeline_run,
)
from backend.modules.permissions.data_access.record_holds import (
    classification_still_applying,
    table_held,
)
from backend.modules.project_branches.copy_on_write import ensure_working_copy
from backend.modules.provenance.mutation_gateway import record_asset_state_write

TransformExecutor = Callable[..., TransformResult]


def execute_transform(
    session: Session,
    transform: Transform,
    *,
    downstream_policy: str | None = None,
    materialization_context: dict[str, Any] | None = None,
    incremental: IncrementalInputs | None = None,
) -> TransformResult:
    if transform.kind == TransformKind.SQL.value:
        return execute_sql_transform(
            session,
            transform,
            downstream_policy=downstream_policy,
            materialization_context=materialization_context,
            incremental=incremental,
        )
    if incremental is not None:
        raise ManagedPipelineValidationError("Only SQL transforms run incrementally")
    if transform.kind == TransformKind.PYTHON.value:
        return execute_python_transform(
            session,
            transform,
            downstream_policy=downstream_policy,
            materialization_context=materialization_context,
        )
    raise ManagedPipelineValidationError(
        f"transform.kind={transform.kind!r} has no executor; managed transform "
        "kinds were removed and only code transforms execute"
    )


def dispatch_transform_node(
    session: Session,
    *,
    project: Project,
    definition_node: _execution_graph.ExecutionNode,
    run_node: ManagedPipelineRunNode,
    run_nodes: dict[str, ManagedPipelineRunNode],
    actor_id: Optional[uuid.UUID],
    now: datetime,
    execute_transform_fn: TransformExecutor | None = None,
) -> None:
    transform_id = _coerce_uuid(definition_node.config.get("transform_id"), "transform_id")
    # The node config pins the logical (Main) transform id. A branch that has
    # already edited the transform owns a working copy under a different id,
    # and a plain get would run Main's version of the code inside the branch.
    transform = visible_scoped_row_or_none(session, Transform, transform_id)
    if (
        transform is None
        or transform.project_id != project.id
        or transform.tenant_id != project.tenant_id
    ):
        raise ManagedPipelineValidationError("transform_id references a missing transform")
    if transform.archived_at is not None:
        raise ManagedPipelineConflictError("transform is archived")
    if definition_node.config.get("published_only") and transform.published_version_id is None:
        raise ManagedPipelineConflictError("transform node requires an approved published version")

    run = session.get(ManagedPipelineRun, run_node.run_id)
    runtime_inputs = _runtime_inputs.runtime_transform_inputs(
        definition_node,
        transform,
        run_nodes,
        all_connector_documents=bool(
            run is not None
            and (run.input_fingerprints or {}).get(_runtime_inputs.REPROCESS_ALL_DOCUMENTS_KEY)
        ),
    )
    effective_inputs = (
        runtime_inputs if runtime_inputs is not None else list(transform.inputs or [])
    )
    input_diagnostics = _transform_input_diagnostics(
        session,
        project=project,
        inputs=effective_inputs,
        binding_mode="runtime" if runtime_inputs is not None else "static",
    )
    if definition_node.config.get("operation_config_overrides") not in (None, {}):
        raise ManagedPipelineValidationError(
            "operation_config_overrides were removed with managed transform "
            "kinds; code transforms do not accept overrides"
        )

    incremental_plan = (
        _incremental.plan_incremental(
            session, project=project, transform=transform, inputs=effective_inputs
        )
        if _incremental.incremental_requested(
            session,
            config=definition_node.config,
            run=run,
            project=project,
            inputs=effective_inputs,
        )
        else None
    )
    if incremental_plan is not None:
        input_diagnostics = {
            **input_diagnostics,
            "incremental": True,
            "new_input_rows": incremental_plan.new_row_count,
        }
        if incremental_plan.new_row_count == 0 and _skip_empty_window(
            session, run_node=run_node, transform=transform, counts=input_diagnostics, now=now
        ):
            return

    _run_state.mark_node_running(run_node, now)
    fingerprint_inputs = {
        "transform_version": transform.version,
        "transform_updated_at": transform.updated_at.isoformat(),
    }
    if runtime_inputs is not None:
        fingerprint_inputs["runtime_inputs"] = runtime_inputs
    run_node.input_fingerprints = {
        "definition_node": _execution_graph.node_input_fingerprint(
            definition_node,
            fingerprint_inputs,
        )
    }
    run_node.counts = {
        "phase": "executing",
        "phase_label": "Executing transform",
        "kind": transform.kind,
        "operation_kind": transform.operation_kind,
        **input_diagnostics,
    }
    session.add(run_node)
    session.flush()
    _events.emit_node_progress(
        session,
        get_pipeline_run(session, project=project, run_id=run_node.run_id),
        run_node,
        phase="executing",
        phase_label="Executing transform",
        message=(
            f"Running {transform.operation_kind or transform.kind} transform "
            f"{transform.display_name}"
        ),
        counts={
            "kind": transform.kind,
            "operation_kind": transform.operation_kind,
            **input_diagnostics,
        },
        now=now,
    )
    session.flush()
    session.commit()
    # Held from before the runtime-inputs swap until the output commits, so a
    # run sharing this transform never sees another run's inputs.
    hold_transform_write(session, transform.id)

    downstream_policy = str(
        definition_node.config.get("downstream_policy") or DOWNSTREAM_POLICY_PIPELINE_DEFERRED
    )
    original_inputs: list[dict[str, Any]] | None = None
    if runtime_inputs is not None:
        # Swapping inputs for the duration of the node writes the transform
        # row twice, so inside a branch it has to be a row the branch owns.
        # ``finalize_transform_run`` forks the transform on every run anyway
        # to stamp last_run_at and the output asset, so this creates no
        # working copy that the run would not have created regardless -- it
        # only moves the fork earlier, so the swap and the restore in the
        # finally block land on the same writable row.
        transform = ensure_working_copy(
            session,
            transform,
            resource_kind=AssetKind.TRANSFORM.value,
            display_name=transform.display_name,
            actor_id=actor_id,
        )
        original_inputs = deepcopy(transform.inputs or [])
        record_asset_state_write(
            session,
            target_kind=AssetKind.TRANSFORM,
            target_id=transform.id,
            project_id=transform.project_id,
            tenant_id=transform.tenant_id,
            actor_id=actor_id,
            operation_type="pipeline_runtime_inputs",
            tool_name="managed_pipeline.transform_runtime",
            emitter=EmitterEnvelope(
                emitter_kind=EMITTER_KIND_SYSTEM,
                user_id=actor_id,
                tool_name="managed_pipeline.transform_runtime",
            ),
            unit_key="asset:whole",
            locator={},
            origin_class=ORIGIN_DETERMINISTIC_SYSTEM,
            metadata_json={"run_node_id": str(run_node.id), "node_key": run_node.node_key},
        )
        transform.inputs = runtime_inputs

    try:
        executor = execute_transform_fn or execute_transform
        result = executor(
            session,
            transform,
            downstream_policy=downstream_policy,
            materialization_context=_runtime_inputs.managed_pipeline_materialization_context(
                project=project,
                definition_node=definition_node,
                run_node=run_node,
                actor_id=actor_id,
            ),
            **({"incremental": incremental_plan.inputs} if incremental_plan else {}),
        )
        if incremental_plan is not None:
            _incremental.commit_incremental(session, transform=transform, plan=incremental_plan)
    except TransformAccessRefreshing as exc:
        # Another run's write hid the output until access catches up; the
        # step wrote nothing, so it runs again once the table is readable.
        raise ManagedPipelineAccessRefreshing() from exc
    except (TransformExecutionError, DBAPIError) as exc:
        # An input this step reads was written moments ago and is held until
        # the access worker classifies it; the step wrote nothing. The refusal
        # arrives raw from input resolution or wrapped by the executor.
        if classification_still_applying(exc):
            raise ManagedPipelineAccessRefreshing() from exc
        from backend.modules.managed_pipelines.typed_io.common import coerce_uuid

        tables = [
            table_id
            for entry in effective_inputs
            if entry.get("kind") == AssetKind.DATATABLE.value
            and (table_id := coerce_uuid(entry.get("id"))) is not None
        ]
        if (
            isinstance(exc.__cause__, TransformInputResolutionError)
            and tables
            and table_held(session, tables)
        ):
            raise ManagedPipelineAccessRefreshing() from exc
        raise
    finally:
        if original_inputs is not None:
            record_asset_state_write(
                session,
                target_kind=AssetKind.TRANSFORM,
                target_id=transform.id,
                project_id=transform.project_id,
                tenant_id=transform.tenant_id,
                actor_id=actor_id,
                operation_type="pipeline_runtime_inputs_restore",
                tool_name="managed_pipeline.transform_runtime",
                emitter=EmitterEnvelope(
                    emitter_kind=EMITTER_KIND_SYSTEM,
                    user_id=actor_id,
                    tool_name="managed_pipeline.transform_runtime",
                ),
                unit_key="asset:whole",
                locator={},
                origin_class=ORIGIN_DETERMINISTIC_SYSTEM,
                metadata_json={"run_node_id": str(run_node.id), "node_key": run_node.node_key},
            )
            transform.inputs = original_inputs
            session.add(transform)

    success_counts: dict[str, Any] = {
        "row_count": result.row_count,
        "output_row_count": result.row_count,
        "phase": "complete",
        "kind": transform.kind,
        "operation_kind": transform.operation_kind,
        **input_diagnostics,
    }
    known_input_rows = int(input_diagnostics["input_row_count"])
    if result.row_count == 0 and known_input_rows > 0:
        qualifier = "" if input_diagnostics["input_row_count_complete"] else "at least "
        warning = (
            f"Transform received {qualifier}{known_input_rows} input rows and produced 0 rows. "
            "The input binding succeeded; inspect the transform's filters and parser against "
            "the upstream data."
        )
        success_counts["empty_output"] = True
        success_counts["warnings"] = [
            {
                "kind": "EmptyTransformOutput",
                "message": warning,
            }
        ]

    _run_state.mark_node_succeeded(
        run_node,
        now=datetime.now(timezone.utc),
        counts=success_counts,
        output_assets=[
            {
                "asset_kind": "datatable",
                "asset_id": str(result.output_datatable_id),
                "role": TRANSFORM_OUTPUT_ROLE,
                "pg_table_name": result.pg_table_name,
                "row_count": result.row_count,
            }
        ],
    )
    session.add(run_node)
    session.flush()


def _skip_empty_window(
    session: Session,
    *,
    run_node: ManagedPipelineRunNode,
    transform: Transform,
    counts: dict[str, Any],
    now: datetime,
) -> bool:
    """Finish a live window with no new input rows without running the transform.

    The existing output table is the step's output, so downstream steps stay wired.
    Returns False when there is no output yet and the transform must run once.
    """

    output = (
        session.get(DataTable, transform.output_asset_id)
        if transform.output_asset_id is not None
        else None
    )
    if output is None or output.archived_at is not None:
        return False
    _run_state.mark_node_running(run_node, now)
    _run_state.mark_node_succeeded(
        run_node,
        now=datetime.now(timezone.utc),
        counts={**counts, "phase": "complete", "row_count": 0, "output_row_count": 0},
        output_assets=[
            {
                "asset_kind": "datatable",
                "asset_id": str(output.id),
                "role": TRANSFORM_OUTPUT_ROLE,
                "pg_table_name": output.pg_table_name,
                "row_count": int(output.row_count or 0),
            }
        ],
    )
    session.add(run_node)
    session.flush()
    return True


def _coerce_uuid(value: Any, field_name: str) -> uuid.UUID:
    if isinstance(value, uuid.UUID):
        return value
    try:
        return uuid.UUID(str(value))
    except (TypeError, ValueError) as exc:
        raise ManagedPipelineValidationError(f"{field_name} must be a UUID") from exc


def _transform_input_diagnostics(
    session: Session,
    *,
    project: Project,
    inputs: list[dict[str, Any]],
    binding_mode: str,
) -> dict[str, Any]:
    """Describe the exact inputs a transform was dispatched with.

    Direct DataTables have authoritative row counts. Query-backed and
    non-tabular inputs are retained in the asset list but make the aggregate
    count partial rather than inventing a cardinality.
    """
    assets: list[dict[str, Any]] = []
    known_rows = 0
    complete = True
    for entry in inputs:
        if not isinstance(entry, dict):
            complete = False
            assets.append({"kind": "invalid", "row_count": None})
            continue
        asset: dict[str, Any] = {
            "name": entry.get("name"),
            "kind": entry.get("kind"),
            "id": entry.get("id"),
            "row_count": None,
        }
        if entry.get("kind") == AssetKind.DATATABLE.value and entry.get("id"):
            try:
                datatable_id = uuid.UUID(str(entry["id"]))
            except (TypeError, ValueError):
                complete = False
            else:
                datatable = session.get(DataTable, datatable_id)
                if datatable is None or datatable.project_id != project.id:
                    complete = False
                else:
                    row_count = int(datatable.row_count or 0)
                    asset["row_count"] = row_count
                    asset["display_name"] = datatable.display_name
                    known_rows += row_count
        else:
            complete = False
        assets.append(asset)
    return {
        "input_binding_mode": binding_mode,
        "input_count": len(inputs),
        "input_row_count": known_rows,
        "input_row_count_complete": complete,
        "input_assets": assets,
    }
