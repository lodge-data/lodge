"""Project Function authoring, review, and dry-run routes."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlmodel import col, select

from backend.api.auth.tenant_capabilities import (
    require_project_confined_tenant_capability,
    require_tenant_capability,
)
from backend.api.deps import get_session, parse_actor, verify_project_access
from backend.api.managed_pipelines.helpers import _load_definition_project, _to_http_error
from backend.api.ontology.function_preview_jobs import (
    router as preview_jobs_router,
)
from backend.api.ontology.function_schemas import (
    FunctionDryRun,
    FunctionDryRunRequest,
    FunctionPackageRequest,
    ProjectFunction,
)
from backend.api.response_docs import documented, documented_list
from backend.core.agent.workflow_automation.function_source_policy import (
    is_default_approved_package,
    package_requirement_identity,
    package_requirement_label,
    validate_function_import_roots,
    validate_function_package_requirements,
    validate_transform_only_function_source,
)
from backend.core.agent.workflow_automation.generation_functions import _ensure_package_requests
from backend.core.auth.base import AuthUser
from backend.models.automation import Function, FunctionPackageAccessRequest
from backend.modules.managed_pipelines import (
    ManagedPipelineConflictError,
    ManagedPipelineNotFoundError,
    ManagedPipelineValidationError,
    definition_to_parts,
)
from backend.modules.managed_pipelines.definitions.edit_access import require_function_editable
from backend.modules.managed_pipelines.function_packages import needs_environment
from backend.modules.managed_pipelines.function_runtime import preview_function_source
from backend.modules.project_branches.copy_on_write import ensure_working_copy

router = APIRouter()
router.include_router(preview_jobs_router)


class FunctionPackageAccessDecision(BaseModel):
    status: str


class FunctionSourceUpdate(BaseModel):
    source_code: str


class FunctionCreate(BaseModel):
    project_id: uuid.UUID
    name: str
    description: str | None = None
    source_code: str
    settings_schema: dict[str, Any] = Field(default_factory=dict)
    input_schema: list[dict[str, Any]] = Field(default_factory=list)
    output_schema: list[dict[str, Any]] = Field(default_factory=list)
    package_requirements: list[str] = Field(default_factory=list)


@router.get("/functions", response_model=documented_list(ProjectFunction))
def list_project_functions(
    project_id: uuid.UUID,
    user: AuthUser = Depends(require_project_confined_tenant_capability("tenant.ontology.manage")),
) -> list[dict[str, Any]]:
    """Every non-archived function in the project - the node
    inspector's picker and the operator authoring surface read this."""

    with get_session() as session:
        project = verify_project_access(session, project_id, user, capability="pipeline.read")
        functions = list(
            session.exec(
                select(Function)
                .where(Function.project_id == project.id)
                .where(Function.tenant_id == project.tenant_id)
                .where(col(Function.archived_at).is_(None))
                .order_by(col(Function.name))
            ).all()
        )
        requests_by_identity = _package_requests_by_identity(session, functions)
        return [_function_read(function, requests_by_identity) for function in functions]


@router.post("/functions", response_model=documented(ProjectFunction), status_code=201)
def create_function(
    body: FunctionCreate,
    user: AuthUser = Depends(require_project_confined_tenant_capability("tenant.ontology.manage")),
) -> dict[str, Any]:
    """Operator-authored function - same ABI and validation as the
    agent path."""

    name = body.name.strip()
    if not name:
        raise HTTPException(status_code=422, detail="name cannot be empty")
    actor_id = parse_actor(user)
    with get_session() as session:
        project = verify_project_access(session, body.project_id, user, capability="pipeline.read")
        try:
            validate_transform_only_function_source(body.source_code, index=0)
            validate_function_package_requirements(body.package_requirements, index=0)
            validate_function_import_roots(body.source_code, body.package_requirements, index=0)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        existing = session.exec(
            select(Function)
            .where(Function.project_id == project.id)
            .where(Function.name == name)
            .where(col(Function.archived_at).is_(None))
        ).first()
        if existing is not None:
            raise HTTPException(
                status_code=409,
                detail=f"a function named {name!r} already exists",
            )
        function = Function(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name=name,
            description=(body.description or "").strip() or None,
            source_code=body.source_code,
            settings_schema=body.settings_schema,
            input_schema=body.input_schema,
            output_schema=body.output_schema,
            package_requirements=body.package_requirements,
            provenance_emitter={},
            ai_provenance={"authored_by": "operator"},
            created_by=actor_id,
        )
        session.add(function)
        _ensure_package_requests(
            session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            actor_id=actor_id,
            requirements=body.package_requirements,
            reason="Requested by function author",
        )
        session.commit()
        session.refresh(function)
        requests_by_identity = _package_requests_by_identity(session, [function])
        return _function_read(function, requests_by_identity)


def _package_requests_by_identity(
    session, functions: list[Function]
) -> dict[tuple[str, str | None], dict[str, Any]]:
    package_identities = {
        package_requirement_identity(requirement)
        for function in functions
        for requirement in function.package_requirements
    }
    package_names = {package_name for package_name, _ in package_identities}
    if not package_names:
        return {}
    project_ids = {function.project_id for function in functions}
    requests = list(
        session.exec(
            select(FunctionPackageAccessRequest)
            .where(col(FunctionPackageAccessRequest.project_id).in_(project_ids))
            .where(col(FunctionPackageAccessRequest.package_name).in_(package_names))
        ).all()
    )
    return {
        (request.package_name, request.version_specifier): _package_request_read(request)
        for request in requests
        if (request.package_name, request.version_specifier) in package_identities
    }


@router.get(
    "/functions/by-definition/{definition_id}", response_model=documented_list(ProjectFunction)
)
def list_definition_functions(
    definition_id: uuid.UUID,
    user: AuthUser = Depends(require_project_confined_tenant_capability("tenant.ontology.manage")),
) -> list[dict[str, Any]]:
    """Return generated function source for function nodes in one workflow."""

    with get_session() as session:
        project, definition = _load_definition_project(session, definition_id, user)
        nodes, _triggers = definition_to_parts(session, definition)
        function_ids: set[uuid.UUID] = set()
        for node in nodes:
            if node.node_type != "function_run":
                continue
            raw = (node.config or {}).get("function_id")
            if raw:
                try:
                    function_ids.add(uuid.UUID(str(raw)))
                except ValueError:
                    continue
        if not function_ids:
            return []
        functions = list(
            session.exec(
                select(Function)
                .where(Function.project_id == project.id)
                .where(Function.tenant_id == project.tenant_id)
                .where(col(Function.id).in_(function_ids))
            ).all()
        )
        package_identities = {
            package_requirement_identity(requirement)
            for function in functions
            for requirement in function.package_requirements
        }
        package_names = {package_name for package_name, _ in package_identities}
        package_requests = (
            list(
                session.exec(
                    select(FunctionPackageAccessRequest)
                    .where(FunctionPackageAccessRequest.project_id == project.id)
                    .where(FunctionPackageAccessRequest.tenant_id == project.tenant_id)
                    .where(col(FunctionPackageAccessRequest.package_name).in_(package_names))
                ).all()
            )
            if package_names
            else []
        )
        requests_by_identity = {
            (request.package_name, request.version_specifier): _package_request_read(request)
            for request in package_requests
            if (request.package_name, request.version_specifier) in package_identities
        }
        return [_function_read(function, requests_by_identity) for function in functions]


@router.patch(
    "/functions/{function_id}",
    response_model=documented(ProjectFunction),
)
def archive_function(
    function_id: uuid.UUID,
    user: AuthUser = Depends(require_project_confined_tenant_capability("tenant.ontology.manage")),
) -> dict[str, Any]:
    """Archive a generated function.

    A function runs inside the project branch where it was authored. Merging
    that branch is the review boundary. The transform-only AST policy, import
    allowlist, and package approvals are enforced on every execution.
    """

    with get_session() as session:
        function = session.get(Function, function_id)
        if function is None:
            raise HTTPException(status_code=404, detail="Function not found")
        verify_project_access(session, function.project_id, user, capability="pipeline.read")
        function = ensure_working_copy(
            session, function, resource_kind="function", display_name=function.name
        )
        function.archived_at = datetime.now(timezone.utc)
        session.add(function)
        session.commit()
        session.refresh(function)
        package_requests = _package_requests_for_function(session, function)
        requests_by_identity = {
            (request.package_name, request.version_specifier): _package_request_read(request)
            for request in package_requests
        }
        return _function_read(function, requests_by_identity)


@router.patch(
    "/functions/{function_id}/source",
    response_model=documented(ProjectFunction),
)
def update_function_source(
    function_id: uuid.UUID,
    body: FunctionSourceUpdate,
    user: AuthUser = Depends(require_project_confined_tenant_capability("tenant.ontology.manage")),
) -> dict[str, Any]:
    """Save edited generated function source."""

    with get_session() as session:
        function = session.get(Function, function_id)
        if function is None:
            raise HTTPException(status_code=404, detail="Function not found")
        verify_project_access(session, function.project_id, user, capability="pipeline.read")
        try:
            validate_transform_only_function_source(body.source_code, index=0)
            validate_function_package_requirements(
                function.package_requirements,
                index=0,
            )
            validate_function_import_roots(
                body.source_code,
                function.package_requirements,
                index=0,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        try:
            require_function_editable(
                session, project_id=function.project_id, function_id=function.id
            )
        except ManagedPipelineConflictError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        function = ensure_working_copy(
            session, function, resource_kind="function", display_name=function.name
        )
        function.source_code = body.source_code
        function.archived_at = None
        session.add(function)
        session.commit()
        session.refresh(function)
        package_requests = _package_requests_for_function(session, function)
        requests_by_identity = {
            (request.package_name, request.version_specifier): _package_request_read(request)
            for request in package_requests
        }
        return _function_read(function, requests_by_identity)


@router.post(
    "/functions/{function_id}/dry-run",
    response_model=documented(FunctionDryRun),
)
def dry_run_function(
    function_id: uuid.UUID,
    body: FunctionDryRunRequest,
    user: AuthUser = Depends(require_project_confined_tenant_capability("tenant.ontology.manage")),
) -> dict[str, Any]:
    """Run generated function source without creating runs, lineage, or assets."""

    with get_session() as session:
        function = session.get(Function, function_id)
        if function is None:
            raise HTTPException(status_code=404, detail="Function not found")
        project = verify_project_access(
            session, function.project_id, user, capability="pipeline.read"
        )
        if needs_environment(function.package_requirements or []):
            raise HTTPException(
                status_code=409,
                detail="Package-backed previews must use the cancellable dry-run-jobs endpoint",
            )
        try:
            manifest = preview_function_source(
                session,
                project=project,
                function=function,
                source_code=body.source_code,
                settings=body.settings,
                inputs=body.inputs,
            )
        except (
            ManagedPipelineConflictError,
            ManagedPipelineValidationError,
            ManagedPipelineNotFoundError,
        ) as exc:
            raise _to_http_error(exc) from exc
        return {
            "function_id": str(function.id),
            "dry_run": True,
            "materialized": False,
            "manifest": manifest,
        }


@router.patch(
    "/function-package-requests/{request_id}",
    response_model=documented(FunctionPackageRequest),
)
def review_function_package_request(
    request_id: uuid.UUID,
    body: FunctionPackageAccessDecision,
    user: AuthUser = Depends(require_tenant_capability("tenant.ontology.manage")),
) -> dict[str, Any]:
    """Approve or deny package access for generated function code."""

    if body.status not in {"approved", "denied"}:
        raise HTTPException(status_code=422, detail="status must be approved or denied")
    actor_id = parse_actor(user)
    with get_session() as session:
        request = session.get(FunctionPackageAccessRequest, request_id)
        if request is None:
            raise HTTPException(status_code=404, detail="Package request not found")
        verify_project_access(session, request.project_id, user, capability="pipeline.read")
        request.status = body.status
        request.reviewed_by = actor_id
        request.reviewed_at = datetime.now(timezone.utc)
        session.add(request)
        session.commit()
        session.refresh(request)
        return _package_request_read(request)


def _package_request_read(request: FunctionPackageAccessRequest) -> dict[str, Any]:
    return {
        "id": str(request.id),
        "package_name": request.package_name,
        "version_specifier": request.version_specifier,
        "status": request.status,
        "reviewed_by": str(request.reviewed_by) if request.reviewed_by else None,
        "reviewed_at": request.reviewed_at.isoformat() if request.reviewed_at else None,
    }


def _function_read(
    function: Function,
    requests_by_identity: dict[tuple[str, str | None], dict[str, Any]],
) -> dict[str, Any]:
    return {
        "id": str(function.id),
        "name": function.name,
        "description": function.description,
        "settings_schema": function.settings_schema,
        "input_schema": function.input_schema,
        "output_schema": function.output_schema,
        "package_requirements": function.package_requirements,
        "package_requests": [
            requests_by_identity[package_requirement_identity(requirement)]
            for requirement in function.package_requirements
            if package_requirement_identity(requirement) in requests_by_identity
        ],
        "source_code": function.source_code,
        "created_at": function.created_at.isoformat(),
        "updated_at": function.updated_at.isoformat(),
    }


def _package_requests_for_function(
    session,
    function: Function,
) -> list[FunctionPackageAccessRequest]:
    package_identities = {
        package_requirement_identity(requirement)
        for requirement in function.package_requirements
        if isinstance(requirement, str) and requirement
    }
    package_names = {package_name for package_name, _ in package_identities}
    if not package_names:
        return []
    requests = list(
        session.exec(
            select(FunctionPackageAccessRequest)
            .where(FunctionPackageAccessRequest.project_id == function.project_id)
            .where(FunctionPackageAccessRequest.tenant_id == function.tenant_id)
            .where(col(FunctionPackageAccessRequest.package_name).in_(package_names))
        ).all()
    )
    return [
        request
        for request in requests
        if (request.package_name, request.version_specifier) in package_identities
    ]


def _unresolved_function_package_requirements(
    session,
    function: Function,
) -> list[str]:
    required_identities = {
        package_requirement_identity(requirement)
        for requirement in function.package_requirements
        if isinstance(requirement, str)
        and requirement
        and not is_default_approved_package(requirement)
    }
    if not required_identities:
        return []
    approved_identities = {
        (request.package_name, request.version_specifier)
        for request in _package_requests_for_function(session, function)
        if request.status == "approved"
    }
    return [
        package_requirement_label(identity)
        for identity in sorted(required_identities - approved_identities)
    ]
