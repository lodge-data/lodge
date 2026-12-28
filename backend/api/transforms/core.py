"""Core transform CRUD, execution, and debug routes."""

from __future__ import annotations

import logging
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlmodel import select

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    parse_actor,
    verify_project_capability,
    verify_project_export_controls,
    verify_project_irb_active,
)
from backend.api.transforms.contracts import (
    DebugTransformResponse,
    RunTransformResponse,
    TransformInputIssue,
)
from backend.api.transforms.helpers import (
    _next_default_transform_name,
    _validate_inputs_or_422,
    _validate_operation_or_422,
    verify_transform_access,
)
from backend.core.auth.base import AuthUser
from backend.core.ontology.branch_scope import visible_scoped_row_or_none
from backend.core.transforms import (
    TransformExecutionError,
    debug_transform,
    execute_python_transform,
    execute_sql_transform,
)
from backend.models.assets.provenance_operations import ORIGIN_HUMAN_AUTHORED
from backend.models.projects.projects import Project
from backend.models.transforms import (
    Transform,
    TransformCreate,
    TransformKind,
    TransformRead,
    TransformUpdate,
    _validate_python_source,
)
from backend.modules.assets import AssetKind
from backend.modules.assets.lifecycle_events import publish_asset_created
from backend.modules.project_branches.copy_on_write import ensure_working_copy
from backend.modules.provenance.mutation_gateway import record_asset_state_write
from backend.modules.transforms.input_contract import collect_transform_input_issues
from backend.modules.versions import TransformSnapshotError, snapshot_transform

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/transforms", tags=["transforms"])


@router.post(
    "",
    response_model=TransformRead,
    status_code=status.HTTP_201_CREATED,
)
def create_transform(
    body: TransformCreate,
    user: AuthUser = Depends(get_current_user),
) -> TransformRead:
    """Author a SQL or Python transform in a project.

    A Python transform must return a ``__lodge_row_sources`` column: for each output
    row, a JSON list of the input rows it was built from,
    ``[{"input": "<input name>", "row_id": "<that row's __row_id>"}]``. Without it no
    value built from the output can be traced to its source, and the response's
    ``warnings`` says so. SQL is traced for you.

    ``kind`` is ``sql`` or ``python``. ``inputs`` names each input table:
    ``[{"name": "machines", "kind": "datatable", "id": "<table id>"}]``; SQL reads
    an input by its ``name``. To run it in a pipeline, add a ``transform_run`` step
    whose config carries this transform's ``transform_id`` with
    ``update_pipeline_definition``. On a live pipeline a SQL transform reads only the
    rows its first input gained since the last window and appends its result.
    """
    with get_session() as session:
        verify_project_capability(session, body.project_id, user, "transform.write")
        project = session.get(Project, body.project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="Project not found")
        verify_project_irb_active(
            session,
            body.project_id,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        verify_project_export_controls(
            session,
            body.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        actor_id = parse_actor(user)
        display_name = _next_default_transform_name(
            session,
            project_id=body.project_id,
            transform_kind=body.kind,
            requested_name=body.display_name,
        )
        existing = session.execute(
            select(Transform).where(
                Transform.project_id == body.project_id,
                Transform.display_name == display_name,
            )
        ).first()
        if existing is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(f"A transform named {display_name!r} already exists in this project."),
            )
        _validate_inputs_or_422(session, project_id=body.project_id, inputs=body.inputs)
        operation_config = _validate_operation_or_422(
            transform_kind=body.kind,
            operation_kind=body.operation_kind,
            operation_config=body.operation_config,
        )
        t = Transform(
            id=uuid.uuid4(),
            tenant_id=project.tenant_id,
            project_id=body.project_id,
            display_name=display_name,
            description=body.description,
            kind=body.kind,
            operation_kind=body.operation_kind,
            operation_config=operation_config,
            source_code=body.source_code,
            inputs=body.inputs,
            schedule_cron=body.schedule_cron,
            auto_rerun_on_upstream=body.auto_rerun_on_upstream,
            created_by=actor_id,
        )
        session.add(t)
        session.flush()
        try:
            snapshot_transform(session, t.id, label="created", actor_id=actor_id)
        except TransformSnapshotError as exc:
            logger.exception("failed to capture v1 snapshot for transform %s", t.id)
            raise HTTPException(status_code=500, detail="snapshot failed") from exc
        publish_asset_created(
            session,
            asset_kind=AssetKind.TRANSFORM,
            asset_id=t.id,
            project_id=t.project_id,
            tenant_id=t.tenant_id,
            actor_id=actor_id,
            payload={
                "name": t.display_name,
                "kind": t.kind,
                "operation_kind": t.operation_kind,
            },
        )
        session.commit()
        session.refresh(t)
        logger.info(
            "Transform created: id=%s project=%s kind=%s actor=%s",
            t.id,
            body.project_id,
            body.kind,
            actor_id,
        )
        return TransformRead.model_validate(t)


@router.get("/{transform_id}", response_model=TransformRead)
def get_transform(
    transform_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> TransformRead:
    with get_session() as session:
        t = session.get(Transform, transform_id)
        if t is None:
            raise HTTPException(status_code=404, detail="Transform not found")
        verify_transform_access(session, t, user, "asset.read.content")
        verify_project_export_controls(
            session,
            t.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
        )
        return TransformRead.model_validate(t)


@router.get(
    "/{transform_id}/input-issues",
    response_model=list[TransformInputIssue],
)
def list_transform_input_issues(
    transform_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> list[TransformInputIssue]:
    """Re-validate the transform's stored inputs without raising."""
    with get_session() as session:
        t = session.get(Transform, transform_id)
        if t is None:
            raise HTTPException(status_code=404, detail="Transform not found")
        verify_transform_access(session, t, user, "asset.read.metadata")
        verify_project_export_controls(
            session,
            t.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_METADATA,
        )
        issues = collect_transform_input_issues(
            session,
            project_id=t.project_id,
            inputs=list(t.inputs or []),
        )
        return [TransformInputIssue.model_validate(issue) for issue in issues]


@router.post(
    "/{transform_id}/run",
    response_model=RunTransformResponse,
    status_code=status.HTTP_201_CREATED,
)
def run_transform(
    transform_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> RunTransformResponse:
    """Execute a transform."""
    with get_session() as session:
        t = session.get(Transform, transform_id)
        if t is None:
            raise HTTPException(status_code=404, detail="Transform not found")
        verify_transform_access(session, t, user, "transform.write")
        verify_project_irb_active(
            session,
            t.project_id,
            operation=ProjectPolicyOperation.ASSET_MATERIALIZE,
        )
        verify_project_export_controls(
            session,
            t.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_MATERIALIZE,
        )
        actor_id = parse_actor(user)
        try:
            if t.kind == TransformKind.SQL.value:
                result = execute_sql_transform(session, t)
            elif t.kind == TransformKind.PYTHON.value:
                result = execute_python_transform(session, t)
            else:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=(
                        f"transform.kind={t.kind!r} has no executor in this build; "
                        "managed transform kinds were removed and only code "
                        "transforms execute."
                    ),
                )
        except TransformExecutionError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=str(exc),
            ) from exc
        session.commit()
        logger.info(
            "Transform run: id=%s output=%s rows=%d actor=%s",
            t.id,
            result.pg_table_name,
            result.row_count,
            actor_id,
        )
        return RunTransformResponse(
            transform_id=t.id,
            output_datatable_id=result.output_datatable_id,
            pg_table_name=result.pg_table_name,
            row_count=result.row_count,
            warnings=TransformRead.model_validate(t).warnings,
        )


@router.post("/{transform_id}/debug", response_model=DebugTransformResponse)
def debug_transform_endpoint(
    transform_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> DebugTransformResponse:
    """Run the transform in dry-run mode without committing output."""
    with get_session() as session:
        t = session.get(Transform, transform_id)
        if t is None:
            raise HTTPException(status_code=404, detail="Transform not found")
        verify_transform_access(session, t, user, "transform.write")
        verify_project_export_controls(
            session,
            t.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_MATERIALIZE,
        )
        result = debug_transform(session, t)

    return DebugTransformResponse(
        transform_id=transform_id,
        kind=result.kind,
        preview_rows=result.preview_rows,
        explain_plan=result.explain_plan,
        captured_stdout=result.captured_stdout,
        error=result.error,
    )


@router.patch("/{transform_id}", response_model=TransformRead)
def update_transform(
    transform_id: uuid.UUID,
    body: TransformUpdate,
    if_match_version: int | None = Query(
        default=None,
        description=(
            "Optimistic concurrency: pass the version you observed on "
            "the GET. If the row's current version doesn't match, the "
            "PATCH is rejected with 409."
        ),
    ),
    user: AuthUser = Depends(get_current_user),
) -> TransformRead:
    """Edit a transform's code, inputs, name or schedule in place.

    Its output table, pipeline steps and mappings stay as they are; the next run
    writes the new result. On a branch, editing a Main transform makes a branch copy
    with a new id. Read ``warnings`` in the response: Python code that does not return
    ``__lodge_row_sources`` breaks source tracing for every value it produces.
    """
    with get_session() as session:
        # A branch that already forked this transform holds it under a new id,
        # so a raw get would report the operator's own working copy missing.
        t = visible_scoped_row_or_none(session, Transform, transform_id)
        if t is None:
            raise HTTPException(status_code=404, detail="Transform not found")
        verify_transform_access(session, t, user, "transform.write")
        verify_project_irb_active(
            session,
            t.project_id,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        verify_project_export_controls(
            session,
            t.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )

        # Hold the row until commit, so the version compared next is the one
        # this edit replaces. Without the lock, an edit still in flight is
        # invisible here: both pass the check and the later one fails on the
        # current-provenance key instead of answering 409.
        session.refresh(t, with_for_update=True)
        if if_match_version is not None and t.version != if_match_version:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    f"Transform was edited by another writer; expected "
                    f"version={if_match_version}, current={t.version}. "
                    "Re-fetch and retry."
                ),
            )

        next_operation_kind = (
            body.operation_kind if body.operation_kind is not None else t.operation_kind
        )
        next_operation_config = (
            body.operation_config
            if body.operation_config is not None
            else dict(t.operation_config or {})
        )
        operation_touched = bool(
            {"operation_kind", "operation_config", "inputs"} & body.model_fields_set
        )
        normalized_operation_config = None
        if operation_touched:
            normalized_operation_config = _validate_operation_or_422(
                transform_kind=t.kind,
                operation_kind=next_operation_kind,
                operation_config=next_operation_config,
            )

        new_display_name = body.display_name
        new_description = body.description
        new_operation_kind = body.operation_kind
        new_source_code = body.source_code
        new_inputs = body.inputs
        new_auto_rerun = body.auto_rerun_on_upstream
        display_name_changed = new_display_name is not None and new_display_name != t.display_name
        description_changed = new_description is not None and new_description != t.description
        operation_kind_changed = (
            new_operation_kind is not None and new_operation_kind != t.operation_kind
        )
        operation_config_changed = (
            normalized_operation_config is not None
            and normalized_operation_config != t.operation_config
        )
        source_code_changed = new_source_code is not None and new_source_code != t.source_code
        if source_code_changed:
            assert new_source_code is not None
            if t.kind == TransformKind.PYTHON.value:
                try:
                    _validate_python_source(new_source_code)
                except ValueError as exc:
                    raise HTTPException(
                        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                        detail=str(exc),
                    ) from exc
        inputs_changed = new_inputs is not None and new_inputs != t.inputs
        if inputs_changed:
            assert new_inputs is not None
            _validate_inputs_or_422(session, project_id=t.project_id, inputs=new_inputs)
        schedule_changed = (
            "schedule_cron" in body.model_fields_set and body.schedule_cron != t.schedule_cron
        )
        auto_rerun_changed = (
            new_auto_rerun is not None and new_auto_rerun != t.auto_rerun_on_upstream
        )
        changed = any(
            (
                display_name_changed,
                description_changed,
                operation_kind_changed,
                operation_config_changed,
                source_code_changed,
                inputs_changed,
                schedule_changed,
                auto_rerun_changed,
            )
        )

        if not changed:
            return TransformRead.model_validate(t)

        # Editing a Main-owned transform while a branch is checked out reached
        # the flush guard and failed as "cannot mutate a Main resource from
        # this branch". Fork first so the edit, its provenance record, and its
        # snapshot all land on the branch-owned copy.
        t = ensure_working_copy(
            session,
            t,
            resource_kind=AssetKind.TRANSFORM.value,
            display_name=t.display_name,
            actor_id=parse_actor(user),
        )

        protected_definition_changed = any(
            (
                operation_kind_changed,
                operation_config_changed,
                source_code_changed,
                inputs_changed,
            )
        )
        if protected_definition_changed:
            record_asset_state_write(
                session,
                target_kind=AssetKind.TRANSFORM,
                target_id=t.id,
                project_id=t.project_id,
                tenant_id=t.tenant_id,
                actor_id=parse_actor(user),
                operation_type="user_edit",
                tool_name="transform.patch",
                unit_key="asset:whole",
                locator={},
                origin_class=ORIGIN_HUMAN_AUTHORED,
            )
        if display_name_changed:
            assert new_display_name is not None
            t.display_name = new_display_name
        if description_changed:
            assert new_description is not None
            t.description = new_description
        if operation_kind_changed:
            assert new_operation_kind is not None
            t.operation_kind = new_operation_kind
        if operation_config_changed:
            assert normalized_operation_config is not None
            t.operation_config = normalized_operation_config
        if source_code_changed:
            assert new_source_code is not None
            t.source_code = new_source_code
        if inputs_changed:
            assert new_inputs is not None
            t.inputs = new_inputs
        if schedule_changed:
            t.schedule_cron = body.schedule_cron
        if auto_rerun_changed:
            assert new_auto_rerun is not None
            t.auto_rerun_on_upstream = new_auto_rerun
        t.version = (t.version or 1) + 1
        session.add(t)
        session.flush()

        try:
            snapshot_transform(
                session,
                t.id,
                label="edit",
                actor_id=parse_actor(user),
            )
        except TransformSnapshotError as exc:
            logger.exception("failed to capture edit snapshot for transform %s", t.id)
            raise HTTPException(status_code=500, detail="snapshot failed") from exc

        session.commit()
        session.refresh(t)
        return TransformRead.model_validate(t)
