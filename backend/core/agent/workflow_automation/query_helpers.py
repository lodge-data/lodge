"""Query helpers for the automation builder agent tool."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import or_
from sqlalchemy.sql.elements import ColumnElement
from sqlmodel import col, select

from backend.core.agent.workflow_automation.function_source_policy import (
    package_requirement_identity,
)
from backend.models.automation import (
    Function,
    FunctionPackageAccessRequest,
)


def definition_id_from(
    payload: dict[str, Any],
    fallback_workspace_id: str | None,
) -> tuple[uuid.UUID | None, str | None]:
    raw = (
        payload.get("definition_id")
        or payload.get("workflow_id")
        or payload.get("workspace_id")
        or fallback_workspace_id
    )
    if raw in (None, ""):
        return None, None
    try:
        return uuid.UUID(str(raw)), None
    except (TypeError, ValueError) as exc:
        return None, f"definition_id must be a UUID: {exc}"


def limit_from(payload: dict[str, Any]) -> int:
    try:
        return max(1, min(int(payload.get("limit", 25)), 100))
    except (TypeError, ValueError):
        return 25


def function_ids(nodes: list[Any]) -> set[uuid.UUID]:
    ids: set[uuid.UUID] = set()
    for node in nodes:
        config = node.config or {}
        raw = config.get("function_id") if isinstance(config, dict) else None
        if raw:
            try:
                ids.add(uuid.UUID(str(raw)))
            except ValueError:
                continue
    return ids


def node_dependencies_by_key(nodes: list[Any]) -> dict[str, list[str]]:
    dependencies: dict[str, list[str]] = {}
    for node in nodes:
        dependencies[node.node_key] = [
            str(dependency["node_key"])
            for dependency in (node.dependencies or [])
            if isinstance(dependency, dict) and dependency.get("node_key")
        ]
    return dependencies


def load_functions(
    session,
    ids: set[uuid.UUID],
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID,
    include_source: bool,
) -> list[dict]:
    if not ids:
        return []
    functions = list(
        session.exec(
            select(Function)
            .where(Function.project_id == project_id)
            .where(Function.tenant_id == tenant_id)
            .where(col(Function.id).in_(ids))
        ).all()
    )
    package_identities = {
        package_requirement_identity(requirement)
        for function in functions
        for requirement in function.package_requirements
        if isinstance(requirement, str) and requirement
    }
    requests = _package_requests(session, package_identities, project_id, tenant_id)
    requests_by_identity = {
        (request.package_name, request.version_specifier): request
        for request in requests
    }
    return [
        {
            "id": str(function.id),
            "name": function.name,
            "description": function.description,
            "settings_schema": function.settings_schema,
            "input_schema": function.input_schema,
            "output_schema": function.output_schema,
            "package_requirements": function.package_requirements,
            "package_requests": [
                {
                    "id": str(requests_by_identity[identity].id),
                    "package_name": requests_by_identity[identity].package_name,
                    "version_specifier": requests_by_identity[identity].version_specifier,
                    "status": requests_by_identity[identity].status,
                }
                for requirement in function.package_requirements
                if isinstance(requirement, str)
                and (identity := package_requirement_identity(requirement))
                in requests_by_identity
            ],
            "source_code": function.source_code if include_source else None,
        }
        for function in functions
    ]


def _package_requests(
    session,
    package_identities: set[tuple[str, str | None]],
    project_id: uuid.UUID,
    tenant_id: uuid.UUID,
) -> list[FunctionPackageAccessRequest]:
    if not package_identities:
        return []
    package_names = {package_name for package_name, _version in package_identities}
    version_specifiers = {
        version
        for _package_name, version in package_identities
        if version is not None
    }
    version_filter: ColumnElement[bool] = col(
        FunctionPackageAccessRequest.version_specifier
    ).in_(
        version_specifiers
    )
    if any(version is None for _package_name, version in package_identities):
        version_filter = or_(
            col(FunctionPackageAccessRequest.version_specifier).is_(None),
            version_filter,
        )
    return list(
        session.exec(
            select(FunctionPackageAccessRequest)
            .where(FunctionPackageAccessRequest.project_id == project_id)
            .where(FunctionPackageAccessRequest.tenant_id == tenant_id)
            .where(col(FunctionPackageAccessRequest.package_name).in_(package_names))
            .where(version_filter)
        ).all()
    )
