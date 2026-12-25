"""Adapters that back an operation with agent-authored work.

These are the same two capabilities managed pipelines already have, reached
from the operational lifecycle at a different granularity: a pipeline node
runs over rows and produces data, an adapter runs over one object and produces
an operation effect. Nothing moved out of pipelines to make this possible --
agents and sandboxed code remain exactly as good at ETL as they were.

The result is handed to the operation's ``effect_schema`` rather than written
directly, so agent and function output passes through the same validation,
ownership, and provenance as every other operation effect.
"""

from __future__ import annotations

import hashlib
import json
from contextlib import nullcontext
from typing import Any

from sqlmodel import Session, col, select

from backend.models.automation import Function
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_operations import (
    OntologyOperationRun,
    OntologyOperationTypeDefinition,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.operations.effects_lineage import (
    _record_function_run_input_lineage,
)
from backend.modules.ontology.operations.errors import OperationValidationError
from backend.modules.ontology.operations.function_inputs import prepare_function_inputs
from backend.modules.ontology.operations.function_precomputed import (
    current_precomputed_function,
    function_input_fingerprint,
)
from backend.modules.ontology.operations.input_snapshots import (
    SNAPSHOT_INDEX_KEY,
    SNAPSHOT_SHA_KEY,
    snapshot_index,
    store_input_snapshot,
)

#: A function's returned payload is bounded before it becomes operation
#: parameters. An unbounded blob here would land in run.result and be replayed
#: into every downstream consumer of the run. The bound covers the function's
#: output and the graph snapshot index; the snapshot itself is stored in
#: ``ontology_operation_input_snapshots`` under its own bound.
_MAX_RESULT_BYTES = 256_000


def execute_function_adapter(
    session: Session,
    *,
    operation_type: OntologyOperationTypeDefinition,
    run: OntologyOperationRun,
    target: Entity,
) -> dict[str, Any]:
    """Back this operation with a sandboxed Python function.

    The deterministic half of judgment work: score, validate, price. The
    function receives the target object and the run's parameters, and returns
    a payload the operation's effects can read.

    Runs through the existing managed-pipeline sandbox rather than a second
    execution path, so the import allowlist, package approvals, resource
    limits, and subprocess timeout all apply unchanged. A second sandbox would
    be a second thing to get wrong.
    """
    from backend.modules.managed_pipelines.errors import (
        ManagedPipelineConflictError,
        ManagedPipelineValidationError,
    )
    from backend.modules.managed_pipelines.function_runtime import (
        preview_function_source,
    )

    config = operation_type.adapter_config or {}
    function = _operation_function(session, operation_type=operation_type, run=run)
    # Function source is edited in place. The run recorded the digest of the
    # source before this savepoint (``pin_function_source``); the sandbox gets
    # exactly that source, passed by value, or the run fails.
    source_code = function.source_code
    if function_source_sha256(source_code) != run.function_source_sha256:
        raise OperationValidationError(
            "function source changed after the run recorded it; execute the run again"
        )

    project = session.get(Project, run.project_id)
    if project is None:
        raise OperationValidationError("operation run project is unavailable")

    prepared = current_precomputed_function()
    if prepared is None:
        from backend.modules.ontology.operations.function_limits import function_runtime_seconds

        runtime_seconds = function_runtime_seconds(config)
        if runtime_seconds is not None and runtime_seconds > 45:
            raise OperationValidationError(
                "extended function runtime requires a worker-backed operational rule"
            )
    if prepared is not None and prepared.run_id != run.id:
        raise OperationValidationError("function result belongs to a different operation run")
    inputs = prepare_function_inputs(
        session,
        run=run,
        target=target,
        config=config,
        as_of=prepared.as_of if prepared is not None else None,
        lock_target=prepared is not None,
    )
    if prepared is not None:
        actual = function_input_fingerprint(
            run=run, operation_type=operation_type, function=function, inputs=inputs.values
        )
        if actual != prepared.fingerprint:
            raise OperationValidationError(
                "function inputs or configuration changed while it was running; run it again"
            )
        from backend.modules.managed_pipelines.function_runtime import _missing_package_approvals

        missing = _missing_package_approvals(session, project, function.package_requirements or [])
        if missing:
            raise ManagedPipelineConflictError(
                "function requires project package approval for: " + ", ".join(missing)
            )
    graph_snapshot_sha256 = inputs.sha256
    graph_snapshot_index = None
    if inputs.graph is not None:
        if inputs.encoded is None or inputs.sha256 is None:
            raise OperationValidationError("function graph input is unavailable")
        # Stored before the function runs. The adapter executes inside the
        # run's savepoint, so a run that fails afterwards (including a refused
        # result below) rolls this row back with it.
        store_input_snapshot(session, run=run, encoded=inputs.encoded, sha256=inputs.sha256)
        # Lineage for the exact entities the function read, not merely their
        # ids in the run result: without this a decision made from this
        # snapshot has no edge back to the graph it was evaluated against.
        _record_function_run_input_lineage(session, run=run, snapshot=inputs.graph)
        graph_snapshot_index = snapshot_index(inputs.graph)
    from backend.modules.managed_pipelines.function_packages import needs_environment
    from backend.modules.ontology.operations.function_cancellation import (
        watch_operation_cancellation,
    )

    if prepared is not None:
        manifest = prepared.manifest
    else:
        needs_packages = needs_environment(function.package_requirements or [])
        cancellation = (
            watch_operation_cancellation(run.id)
            if needs_packages or run.proposed_by_kind == "operational_rule"
            else nullcontext()
        )
        with cancellation as cancel_event:
            kwargs = {"cancel_event": cancel_event} if cancel_event is not None else {}
            if config.get("save_tables") is True:
                kwargs["dry_run"] = False
            try:
                manifest = preview_function_source(
                    session,
                    project=project,
                    function=function,
                    source_code=source_code,
                    settings=dict(run.parameters or {}),
                    inputs=inputs.values,
                    **kwargs,
                )
            except (ManagedPipelineConflictError, ManagedPipelineValidationError) as exc:
                # The function refused or could not run. Its reason is written for
                # people (a source line or a limit, never a value it read), so the
                # person who approved the action is told it.
                raise OperationValidationError(
                    f"This action's function stopped, so nothing changed. {exc}"
                ) from exc
    from backend.modules.ontology.operations.function_tables import split_table_outputs

    manifest, table_outputs = split_table_outputs(config, manifest)
    result = _bounded_result(manifest)
    computed_parameters = _computed_parameters(config, result)
    stored_result = dict(result)
    if computed_parameters is not None:
        stored_result.pop("operation_parameters")
    # The durable shape: computed parameters are transient here (the lifecycle
    # validates and moves them into ``run.parameters``), and the graph input is
    # cited by digest and index rather than copied. This is what the bound
    # measures.
    durable_result: dict[str, Any] = {
        "adapter": "function",
        "function_id": str(function.id),
        "target_entity_id": str(target.id),
        "result": stored_result,
    }
    if graph_snapshot_sha256 is not None:
        durable_result[SNAPSHOT_SHA_KEY] = graph_snapshot_sha256
        durable_result[SNAPSHOT_INDEX_KEY] = graph_snapshot_index
    _bounded_result(durable_result)
    if computed_parameters is not None:
        durable_result["computed_parameters"] = computed_parameters
    if table_outputs:
        durable_result["_function_tables"] = table_outputs
    return durable_result


def function_source_sha256(source_code: str) -> str:
    """SHA-256 of function source as the UTF-8 bytes handed to the sandbox."""

    return hashlib.sha256(source_code.encode("utf-8")).hexdigest()


def pin_function_source(
    session: Session,
    *,
    operation_type: OntologyOperationTypeDefinition,
    run: OntologyOperationRun,
) -> None:
    """Record on the run the digest of the function source it is about to run.

    Called before the execution savepoint, so a run that fails keeps the
    digest of the code that failed. A function that cannot be resolved records
    no digest; the adapter then refuses the run inside the savepoint with the
    reason, where the failure is recorded on the run.
    """

    try:
        function = _operation_function(session, operation_type=operation_type, run=run)
    except OperationValidationError:
        run.function_source_sha256 = None
        return
    run.function_source_sha256 = function_source_sha256(function.source_code)


def _operation_function(
    session: Session,
    *,
    operation_type: OntologyOperationTypeDefinition,
    run: OntologyOperationRun,
) -> Function:
    function_id = (operation_type.adapter_config or {}).get("function_id")
    if not function_id:
        raise OperationValidationError("function adapter requires adapter_config.function_id")
    function = session.exec(select(Function).where(col(Function.id) == function_id)).first()
    if function is None or function.archived_at is not None:
        raise OperationValidationError("function is unavailable")
    if function.project_id != run.project_id:
        raise OperationValidationError("function belongs to a different project")
    return function


def _computed_parameters(config: dict[str, Any], manifest: dict[str, Any]) -> dict[str, Any] | None:
    declared = config.get("output_parameters")
    if declared is None:
        return None
    raw = manifest.get("operation_parameters")
    if not isinstance(raw, dict):
        raise OperationValidationError(
            "function manifest must include operation_parameters for configured outputs"
        )
    expected = set(declared)
    actual = set(raw)
    if actual != expected:
        missing = sorted(expected - actual)
        extra = sorted(actual - expected)
        detail = []
        if missing:
            detail.append("missing " + ", ".join(missing))
        if extra:
            detail.append("undeclared " + ", ".join(extra))
        raise OperationValidationError(
            "function operation_parameters do not match output_parameters: " + "; ".join(detail)
        )
    return {name: raw[name] for name in declared}


def _bounded_result(manifest: Any) -> Any:
    """Refuse an oversized payload rather than truncating it.

    Truncating would hand the effect schema a silently incomplete value, which
    is worse than a visible failure: the operation would apply a decision made
    from half its evidence.
    """
    try:
        encoded = json.dumps(manifest, default=str)
    except (TypeError, ValueError) as exc:
        raise OperationValidationError(
            f"function returned a value that is not JSON-serializable: {exc}"
        ) from exc
    if len(encoded.encode("utf-8")) > _MAX_RESULT_BYTES:
        raise OperationValidationError(
            "function returned more than "
            f"{_MAX_RESULT_BYTES} bytes; return a summary the effects can read"
        )
    return manifest


__all__ = ["execute_function_adapter", "function_source_sha256", "pin_function_source"]
