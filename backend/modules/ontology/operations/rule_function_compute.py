"""Run an expensive rule function without holding its source-row locks."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timezone

from sqlmodel import Session

from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.automation import Function
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_operations import (
    OntologyOperationRun,
    OntologyOperationTypeDefinition,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.operations.authority import run_effect_scope, writing_actor_id
from backend.modules.ontology.operations.errors import OperationValidationError
from backend.modules.ontology.operations.function_cancellation import watch_operation_cancellation
from backend.modules.ontology.operations.function_inputs import prepare_function_inputs
from backend.modules.ontology.operations.function_precomputed import (
    PrecomputedFunction,
    function_input_fingerprint,
)


def compute_rule_function(
    session: Session,
    *,
    run: OntologyOperationRun,
    operation_type: OntologyOperationTypeDefinition,
    function: Function,
    runtime_seconds: int,
    lease_check: Callable[[], None],
    report_stage: Callable[[str], None],
) -> PrecomputedFunction:
    from backend.modules.managed_pipelines.errors import ManagedPipelineValidationError
    from backend.modules.managed_pipelines.function_runtime import preview_function_source

    target = session.get(Entity, run.target_entity_id)
    project = session.get(Project, run.project_id)
    actor_id = writing_actor_id(run)
    if target is None or project is None or actor_id is None:
        raise OperationValidationError("operation function input is unavailable")
    run_id, tenant_id, source = run.id, run.tenant_id, function.source_code
    function_copy = Function.model_validate(function.model_dump())
    project_copy = Project.model_validate(project.model_dump())
    settings = dict(run.parameters or {})
    as_of = datetime.now(timezone.utc)
    try:
        with (
            tenant_scope(tenant_id),
            principal_scope(AccessPrincipal("user", str(actor_id))),
            watch_operation_cancellation(run_id) as cancelled,
        ):

            def check_cancel() -> None:
                if cancelled.is_set():
                    raise ManagedPipelineValidationError("function execution cancelled")

            with run_effect_scope(session, run):
                inputs = prepare_function_inputs(
                    session,
                    run=run,
                    target=target,
                    config=operation_type.adapter_config or {},
                    as_of=as_of,
                    lock_target=True,
                    check_cancel=check_cancel,
                )
                fingerprint = function_input_fingerprint(
                    run=run, operation_type=operation_type, function=function, inputs=inputs.values
                )
            check_cancel()
            # No effects or snapshots have been written. Release source locks
            # before computing; finalization reads the same inputs again.
            session.commit()
            lease_check()
            check_cancel()
            report_stage("preparing")

            def packages_ready() -> None:
                session.commit()
                check_cancel()
                report_stage("executing")

            output_options = (
                {"dry_run": False}
                if (operation_type.adapter_config or {}).get("save_tables") is True
                else {}
            )
            manifest = preview_function_source(
                session,
                project=project_copy,
                function=function_copy,
                source_code=source,
                settings=settings,
                inputs=inputs.values,
                cancel_event=cancelled,
                packages_ready=packages_ready,
                runtime_seconds=runtime_seconds,
                **output_options,
            )
    finally:
        # Do not retain an open read transaction through finalization, including
        # when package preparation or sandbox execution fails.
        session.rollback()
    lease_check()
    return PrecomputedFunction(
        run_id=run_id, as_of=as_of, fingerprint=fingerprint, manifest=manifest
    )
