"""Function node runtime for managed pipelines."""

from __future__ import annotations

import subprocess as subprocess
import sys
import tempfile
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from sqlmodel import Session

import backend.core.sandbox.os_launch as os_launch  # noqa: F401 -- re-exported for tests
import backend.modules.managed_pipelines.events as _events
import backend.modules.managed_pipelines.graph.execution as _execution_graph
import backend.modules.managed_pipelines.runs.state as _run_state
from backend.core.agent.workflow_automation.function_source_policy import BOUNDARY_IMPORT_ROOTS
from backend.models.automation import Function, FunctionRunManifest
from backend.models.pipelines.runs import ManagedPipelineRun, ManagedPipelineRunNode
from backend.models.projects.projects import Project
from backend.modules.managed_pipelines.function_inputs import (
    function_inputs as _function_inputs,
)
from backend.modules.managed_pipelines.function_manifest import (
    _validate_output_manifest,
    _validate_preview_manifest,
)
from backend.modules.managed_pipelines.function_materialize import (
    _function_output_lineage_asset as _function_output_lineage_asset,
)
from backend.modules.managed_pipelines.function_materialize import (
    _materialize_inline_outputs,
)
from backend.modules.managed_pipelines.function_packages import (
    function_environment,
    needs_environment,
    watch_package_cancellation,
)
from backend.modules.managed_pipelines.function_policy import (
    _allowed_import_roots,
    _blocked_import_roots,
    _missing_package_approvals,
    _validate_function_boundary_policy,
    _validate_function_boundary_policy_for_source,
)
from backend.modules.managed_pipelines.function_settings import validate_function_settings
from backend.modules.managed_pipelines.function_staged_tables import StagedTables
from backend.modules.managed_pipelines.function_subprocess import (
    _MAX_STREAMED_OUTPUTS_BYTES as _MAX_STREAMED_OUTPUTS_BYTES,
)
from backend.modules.managed_pipelines.function_subprocess import (
    _execute_function_subprocess,
)
from backend.modules.managed_pipelines.function_subprocess import (
    _json_safe as _json_safe,
)
from backend.modules.managed_pipelines.function_subprocess import (
    _merge_streamed_outputs as _merge_streamed_outputs,
)
from backend.modules.managed_pipelines.function_subprocess import (
    _run_function_subprocess as _run_function_subprocess,
)
from backend.modules.managed_pipelines.function_subprocess import (
    _runner_limits as _runner_limits,
)
from backend.modules.managed_pipelines.function_subprocess import (
    _stage_input_blobs as _stage_input_blobs,
)
from backend.modules.managed_pipelines.runtime.inputs import REPROCESS_ALL_DOCUMENTS_KEY
from backend.modules.managed_pipelines.service import (
    ManagedPipelineConflictError,
    ManagedPipelineValidationError,
    get_pipeline_run,
)
from backend.modules.managed_pipelines.test_scenarios import (
    sum_output_asset_row_counts,
)
from backend.modules.managed_pipelines.validation.refs import coerce_uuid


def dispatch_function_node(
    session: Session,
    *,
    project: Project,
    definition_node: _execution_graph.ExecutionNode,
    run_node: ManagedPipelineRunNode,
    run_nodes: dict[str, ManagedPipelineRunNode],
    actor_id: Optional[uuid.UUID],
    now: datetime,
) -> None:
    # Input tables too large for memory wait here between being read and run.
    with tempfile.TemporaryDirectory(prefix="function-tables-") as staging:
        _dispatch_function_node(
            session,
            project=project,
            definition_node=definition_node,
            run_node=run_node,
            run_nodes=run_nodes,
            actor_id=actor_id,
            now=now,
            staged_tables=StagedTables(Path(staging)),
        )


def _dispatch_function_node(
    session: Session,
    *,
    project: Project,
    definition_node: _execution_graph.ExecutionNode,
    run_node: ManagedPipelineRunNode,
    run_nodes: dict[str, ManagedPipelineRunNode],
    actor_id: Optional[uuid.UUID],
    now: datetime,
    staged_tables: StagedTables,
) -> None:
    function_id = coerce_uuid(definition_node.config.get("function_id"), "function_id")
    function = session.get(Function, function_id)
    if (
        function is None
        or function.project_id != project.id
        or function.tenant_id != project.tenant_id
    ):
        raise ManagedPipelineValidationError("function_id references a missing function")
    if function.archived_at is not None:
        raise ManagedPipelineConflictError("function is archived")

    _validate_function_boundary_policy(function)
    missing_packages = _missing_package_approvals(session, project, function.package_requirements)
    if missing_packages:
        raise ManagedPipelineConflictError(
            "function requires project package approval for: " + ", ".join(missing_packages)
        )
    # The worker commits progress before running. Retain the reviewed source
    # and requirements even if an editor changes the Function meanwhile.
    function = Function.model_validate(function.model_dump())
    allowed_import_roots = _allowed_import_roots(function.package_requirements)
    blocked_imports = _blocked_import_roots(function.source_code, allowed_import_roots)
    if blocked_imports and not needs_environment(function.package_requirements or []):
        raise ManagedPipelineConflictError(
            "function imports are not approved: " + ", ".join(blocked_imports)
        )

    settings = validate_function_settings(
        function,
        definition_node.config.get("settings"),
    )

    from backend.modules.managed_pipelines.actor_access import actor_reader, run_actor

    run = session.get(ManagedPipelineRun, run_node.run_id)
    if run is None:
        raise ManagedPipelineValidationError("Pipeline run is unavailable")
    person = run_actor(session, project, run)
    with actor_reader(session, project, person) as reader:
        inputs = _function_inputs(
            reader,
            project,
            definition_node,
            run_nodes,
            all_connector_documents=_reprocesses_all_documents(reader, run_node),
            staged_tables=staged_tables,
        )
        from backend.modules.managed_pipelines.runtime.snapshot_capture import seal_function_inputs

        seal_function_inputs(session, project, run_node, person, inputs, reader=reader)
    context = {
        "settings": settings,
        "inputs": inputs,
        "run": {
            "run_node_id": str(run_node.id),
            "node_key": run_node.node_key,
            "project_id": str(project.id),
            "tenant_id": str(project.tenant_id),
            "actor_id": str(actor_id) if actor_id is not None else None,
        },
    }

    _run_state.mark_node_running(run_node, now)
    run_node.input_fingerprints = {
        "definition_node": _execution_graph.node_input_fingerprint(
            definition_node,
            {
                "function_updated_at": function.updated_at.isoformat(),
                "input_assets": context["inputs"],
            },
        )
    }
    preparing_packages = needs_environment(function.package_requirements or [])
    phase = "preparing_packages" if preparing_packages else "executing"
    phase_label = "Preparing packages" if preparing_packages else "Executing function"
    run_node.counts = {
        "phase": phase,
        "phase_label": phase_label,
        "function_id": str(function.id),
        "package_count": len(function.package_requirements or []),
    }
    session.add(run_node)
    session.flush()
    _events.emit_node_progress(
        session,
        get_pipeline_run(session, project=project, run_id=run_node.run_id),
        run_node,
        phase=phase,
        phase_label=phase_label,
        message=(
            f"Preparing packages for {function.name}"
            if preparing_packages
            else f"Running function {function.name}"
        ),
        counts=run_node.counts,
        now=now,
    )
    session.flush()
    session.commit()

    def packages_ready() -> None:
        if not preparing_packages:
            return
        run_node.counts = {
            **run_node.counts,
            "phase": "executing",
            "phase_label": "Executing function",
        }
        session.add(run_node)
        _events.emit_node_progress(
            session,
            get_pipeline_run(session, project=project, run_id=run_node.run_id),
            run_node,
            phase="executing",
            phase_label="Executing function",
            message=f"Running function {function.name}",
            counts=run_node.counts,
            now=datetime.now(timezone.utc),
        )
        session.commit()

    manifest = _execute_with_environment(
        session,
        project,
        function,
        context,
        allowed_import_roots,
        cancel_run_id=run_node.run_id if preparing_packages else None,
        packages_ready=packages_ready,
        staged_tables=staged_tables,
    )
    manifest = _materialize_inline_outputs(
        session,
        project,
        function,
        definition_node,
        run_node,
        manifest,
    )
    output_assets = _function_output_assets(
        _validate_output_manifest(session, project, manifest),
        function=function,
        run_node=run_node,
    )
    session.add(
        FunctionRunManifest(
            tenant_id=project.tenant_id,
            project_id=project.id,
            function_id=function.id,
            run_node_id=run_node.id,
            manifest=manifest,
        )
    )
    _run_state.mark_node_succeeded(
        run_node,
        now=datetime.now(timezone.utc),
        counts={
            "phase": "complete",
            "function_id": str(function.id),
            "output_count": len(output_assets),
            # Total rows across output assets, so run summaries and test
            # assertions (metric "row_count") read this node like any other.
            "row_count": sum_output_asset_row_counts(output_assets),
        },
        output_assets=output_assets,
    )
    session.add(run_node)
    session.flush()
    # The caller may immediately execute a long synchronous downstream node
    # (geocoding is intentionally rate-limited and can take minutes). Persist
    # this success before that work starts so scheduler nudges do not keep
    # seeing the function as running and falsely expire it after 90 seconds.
    session.commit()


def preview_function_source(
    session: Session,
    *,
    project: Project,
    function: Function,
    source_code: str | None = None,
    settings: dict[str, Any] | None = None,
    inputs: list[dict[str, Any]] | None = None,
    cancel_event: threading.Event | None = None,
    packages_ready=None,
    runtime_seconds: int | None = None,
    dry_run: bool = True,
) -> dict[str, Any]:
    """Execute function code in the governed sandbox without materializing outputs."""

    if function.archived_at is not None:
        raise ManagedPipelineConflictError("function is archived")
    if function.project_id != project.id or function.tenant_id != project.tenant_id:
        raise ManagedPipelineValidationError("function belongs to a different project")
    function = Function.model_validate(function.model_dump())

    effective_source = source_code if source_code is not None else function.source_code
    _validate_function_boundary_policy_for_source(
        effective_source,
        function.package_requirements or [],
    )
    missing_packages = _missing_package_approvals(session, project, function.package_requirements)
    if missing_packages:
        raise ManagedPipelineConflictError(
            "function requires project package approval for: " + ", ".join(missing_packages)
        )
    allowed_import_roots = _allowed_import_roots(function.package_requirements)
    blocked_imports = _blocked_import_roots(effective_source, allowed_import_roots)
    if blocked_imports and not needs_environment(function.package_requirements or []):
        raise ManagedPipelineConflictError(
            "function imports are not approved: " + ", ".join(blocked_imports)
        )

    validated_settings = validate_function_settings(function, settings or {})
    context = {
        "settings": validated_settings,
        "inputs": inputs or [],
        "run": {
            "dry_run": dry_run,
            "function_id": str(function.id),
            "project_id": str(project.id),
            "tenant_id": str(project.tenant_id),
        },
    }
    # The source travels as an argument: assigning it onto the Function row,
    # even briefly, is a write the branch guard refuses when a branch run
    # previews a function that lives on Main.
    manifest = _execute_with_environment(
        session,
        project,
        function,
        context,
        allowed_import_roots,
        source_code=effective_source,
        external_cancel_event=cancel_event,
        packages_ready=packages_ready,
        runtime_seconds=runtime_seconds,
    )
    return _validate_preview_manifest(manifest)


def _execute_with_environment(
    session: Session,
    project: Project,
    function: Function,
    context: dict[str, Any],
    allowed_roots: set[str],
    *,
    source_code: str | None = None,
    cancel_run_id: uuid.UUID | None = None,
    external_cancel_event: threading.Event | None = None,
    packages_ready=None,
    runtime_seconds: int | None = None,
    staged_tables: StagedTables | None = None,
) -> dict[str, Any]:
    with (
        watch_package_cancellation(cancel_run_id) as run_cancel_event,
        function_environment(
            session, project, function, cancel_event=external_cancel_event or run_cancel_event
        ) as (
            package_path,
            metadata,
        ),
    ):
        cancel_event = external_cancel_event or run_cancel_event
        roots = set(allowed_roots)
        if metadata:
            roots = _allowed_import_roots([])
            roots.update(
                set(metadata["import_roots"]) - BOUNDARY_IMPORT_ROOTS - sys.stdlib_module_names
            )
        blocked = _blocked_import_roots(source_code or function.source_code, roots)
        if blocked:
            raise ManagedPipelineConflictError(
                "function imports are not approved: " + ", ".join(blocked)
            )
        if cancel_event is not None and cancel_event.is_set():
            raise ManagedPipelineValidationError("package preparation cancelled")
        missing_packages = _missing_package_approvals(
            session, project, function.package_requirements or []
        )
        if missing_packages:
            raise ManagedPipelineConflictError(
                "function requires project package approval for: " + ", ".join(missing_packages)
            )
        if packages_ready is not None:
            packages_ready()
        kwargs: dict[str, Any] = {}
        if source_code is not None:
            kwargs["source_code"] = source_code
        if package_path is not None:
            kwargs["package_path"] = package_path
        if cancel_event is not None:
            kwargs["cancel_event"] = cancel_event
        if runtime_seconds is not None:
            kwargs["runtime_seconds"] = runtime_seconds
        if staged_tables:
            kwargs["staged_tables"] = staged_tables
        manifest = _execute_function_subprocess(function, context, roots, **kwargs)
        if metadata:
            manifest["package_environment"] = {
                key: metadata[key]
                for key in (
                    "requirements",
                    "lock",
                    "archive_key",
                    "sha256",
                    "import_roots",
                    "manifest_key",
                )
            }
        return manifest


def _function_output_assets(
    output_assets: list[dict[str, Any]],
    *,
    function: Function,
    run_node: ManagedPipelineRunNode,
) -> list[dict[str, Any]]:
    return [
        {
            **asset,
            "function_id": str(function.id),
            "function_name": function.name,
            "function_emitter": dict(function.provenance_emitter or {}),
            "ai_provenance": dict(function.ai_provenance or {}),
            "run_node_id": str(run_node.id),
        }
        for asset in output_assets
    ]


def _reprocesses_all_documents(session: Session, run_node: ManagedPipelineRunNode) -> bool:
    """Whether the run was started with ``reprocess_all_documents``."""
    run = session.get(ManagedPipelineRun, run_node.run_id)
    return isinstance(run, ManagedPipelineRun) and bool(
        (run.input_fingerprints or {}).get(REPROCESS_ALL_DOCUMENTS_KEY)
    )
