"""Import-boundary and package-approval policy checks for functions."""

from __future__ import annotations

from sqlmodel import Session, col, select

from backend.core.agent.workflow_automation.function_source_policy import (
    allowed_function_import_roots,
    blocked_function_import_roots,
    is_default_approved_package,
    package_requirement_identity,
    package_requirement_label,
    validate_function_package_requirements,
    validate_transform_only_function_source,
)
from backend.models.automation import Function, FunctionPackageAccessRequest
from backend.models.projects.projects import Project
from backend.modules.managed_pipelines.service import (
    ManagedPipelineConflictError,
    ManagedPipelineValidationError,
)

_APPROVED_PACKAGE_STATUS = "approved"


def _validate_function_boundary_policy(function: Function) -> None:
    _validate_function_boundary_policy_for_source(
        function.source_code or "",
        function.package_requirements or [],
    )


def _validate_function_boundary_policy_for_source(
    source_code: str,
    package_requirements: list[str],
) -> None:
    try:
        validate_transform_only_function_source(source_code, index=0)
        validate_function_package_requirements(package_requirements, index=0)
    except ValueError as exc:
        raise ManagedPipelineConflictError(str(exc)) from exc


def _allowed_import_roots(requirements: list[str]) -> set[str]:
    return allowed_function_import_roots(requirements)


def _blocked_import_roots(source_code: str, allowed_roots: set[str]) -> list[str]:
    try:
        return blocked_function_import_roots(source_code, allowed_roots)
    except ValueError as exc:
        raise ManagedPipelineValidationError(
            "function source has invalid syntax"
        ) from exc


def _missing_package_approvals(
    session: Session,
    project: Project,
    requirements: list[str],
) -> list[str]:
    required_identities = sorted(
        {
            package_requirement_identity(requirement)
            for requirement in requirements or []
            if isinstance(requirement, str) and requirement.strip()
            and not is_default_approved_package(requirement)
        }
    )
    if not required_identities:
        return []
    package_names = {package_name for package_name, _ in required_identities}
    stmt = (
        select(FunctionPackageAccessRequest)
        .where(FunctionPackageAccessRequest.project_id == project.id)
        .where(FunctionPackageAccessRequest.tenant_id == project.tenant_id)
        .where(FunctionPackageAccessRequest.status == _APPROVED_PACKAGE_STATUS)
        .where(col(FunctionPackageAccessRequest.package_name).in_(package_names))
    )
    approved = {
        (request.package_name, request.version_specifier)
        for request in session.exec(stmt).all()
    }
    return [
        package_requirement_label(identity)
        for identity in required_identities
        if identity not in approved
    ]
