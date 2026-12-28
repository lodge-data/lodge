"""Existing operation handlers under a publication-bound, authenticated user.

The catalogue is transport metadata. Authority still comes from the person's
live project role, record policies and each ordinary operation handler.
"""

from __future__ import annotations

import functools
import inspect
from collections.abc import Callable
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Response
from fastapi.routing import APIRoute
from pydantic import Field
from sqlalchemy.exc import OperationalError

from backend.api.deps import get_session
from backend.api.ontology import entity_operations, operation_detail_reads, operations_mutate
from backend.api.ontology import operations as operation_api
from backend.api.ontology.operations_schemas import OperationRunCreate
from backend.api.public_apps.action_scope import PublicAppAction, authenticated_public_app_action
from backend.api.public_apps.caching import payload_encoder
from backend.api.public_apps.member_capabilities import member_capability_routes
from backend.api.public_apps.reads import PUBLIC_APP_PREFIX
from backend.api.public_apps.scope import NO_STORE_HEADERS, public_budget_exceeded, public_not_found
from backend.api.public_apps.wrapping import original_route
from backend.core.db.statement_budget import StatementBudgetExceeded, is_statement_timeout
from backend.core.ontology.branch_scope import visible_scoped_row_or_none
from backend.core.ontology.branch_visibility import is_main_owned
from backend.models.knowledge.entities import Entity
from backend.modules.ontology.operations.run_scope import load_operation_run
from backend.modules.permissions.data_access.operation_gate import FieldWriteRefused

router = APIRouter(prefix=PUBLIC_APP_PREFIX, tags=["public-apps"])
_ACTION = "lodge_public_action"
_PINNED = {"user", "project_id", "app_workspace_id"}


class PublicOperationRunCreate(OperationRunCreate):
    """App code acts as the person; it cannot declare trusted producer evidence."""

    proposed_by_kind: Literal["user"] = "user"
    source_refs: list[dict[str, Any]] = Field(default_factory=list, max_length=0)


def _variant(source: APIRoute) -> Callable[..., Any]:
    """Replace authority-bearing inputs; preserve method, body and normal handler."""
    endpoint = source.endpoint
    signature = inspect.signature(endpoint, eval_str=True)
    parameters = []
    for parameter in signature.parameters.values():
        if parameter.name in _PINNED:
            continue
        if parameter.annotation is OperationRunCreate:
            parameter = parameter.replace(annotation=PublicOperationRunCreate)
        parameters.append(parameter.replace(kind=inspect.Parameter.KEYWORD_ONLY))
    parameters.append(
        inspect.Parameter(
            _ACTION,
            inspect.Parameter.KEYWORD_ONLY,
            annotation=PublicAppAction,
            default=Depends(authenticated_public_app_action),
        )
    )
    encode = payload_encoder(source.response_model)

    @functools.wraps(endpoint)
    def serve(**kwargs: Any) -> Response:
        action: PublicAppAction = kwargs.pop(_ACTION)
        scope = action.app.scope
        kwargs.update(user=action.user, project_id=scope.project_id)
        if "app_workspace_id" in signature.parameters:
            # A frame cannot omit or forge its app attribution to masquerade
            # as a person making a native approval decision.
            if scope.app_workspace_id is None:
                raise public_not_found()
            kwargs["app_workspace_id"] = scope.app_workspace_id
        try:
            with action.action_scope():
                if run_id := kwargs.get("run_id"):
                    with get_session() as session:
                        run = load_operation_run(session, run_id, project_id=scope.project_id)
                        if run is None or not is_main_owned(run, session):
                            raise public_not_found()
                        target = visible_scoped_row_or_none(session, Entity, run.target_entity_id)
                        if (
                            target is None
                            or target.project_id != scope.project_id
                            or target.tenant_id != scope.tenant_id
                        ):
                            raise public_not_found()
                result = endpoint(**kwargs)
                body = encode(result)
        except FieldWriteRefused as exc:
            # Raised only once the viewer may write the record, so naming the
            # fields they sent says only that they may not change them.
            raise HTTPException(403, exc.as_detail(), headers=NO_STORE_HEADERS) from exc
        except HTTPException as exc:
            code = 404 if exc.status_code in (401, 403, 404) else exc.status_code
            raise HTTPException(
                code,
                "Not found." if code == 404 else exc.detail,
                headers={**(exc.headers or {}), **NO_STORE_HEADERS},
            ) from exc
        except (OperationalError, StatementBudgetExceeded) as exc:
            if isinstance(exc, StatementBudgetExceeded) or is_statement_timeout(exc):
                raise public_budget_exceeded() from exc
            raise
        return Response(
            body,
            status_code=source.status_code or 200,
            media_type="application/json",
            headers=NO_STORE_HEADERS,
        )

    del serve.__wrapped__
    serve.__signature__ = signature.replace(  # type: ignore[attr-defined]
        parameters=parameters, return_annotation=inspect.Signature.empty
    )
    return serve


# Every route requires a Lodge-issued app credential, including the reads used
# to prepare a proposal. Anonymous and guest read credentials cannot act.
_ENDPOINTS = (
    ("GET", operation_api.router, operation_api.get_operation_types),
    ("GET", entity_operations.router, entity_operations.entity_operations),
    ("GET", operation_api.router, operation_api.get_operation_runs),
    ("GET", operation_detail_reads.router, operation_detail_reads.get_operation_run),
    ("GET", operation_detail_reads.router, operation_detail_reads.get_operation_run_events),
    ("POST", operation_api.router, operation_api.post_operation_run),
    ("POST", operations_mutate.router, operations_mutate.approve_run),
    ("POST", operations_mutate.router, operations_mutate.cancel_run),
    ("POST", operations_mutate.router, operations_mutate.execute_run),
    ("POST", operations_mutate.router, operations_mutate.request_revision_run),
    ("PATCH", operation_api.router, operation_api.patch_run_parameters),
    ("PATCH", operation_api.router, operation_api.patch_run_target_properties),
)


def operation_routes() -> list[dict[str, str]]:
    return [
        {
            "method": method,
            "path": "/ontology" + route.path,
            "source_path": "/ontology" + route.path,
        }
        for method, source, endpoint in _ENDPOINTS
        for route in [original_route(source, endpoint, method)]
    ] + member_capability_routes()


for method, source, endpoint in _ENDPOINTS:
    route = original_route(source, endpoint, method)
    router.add_api_route(
        "/ontology" + route.path,
        _variant(route),
        methods=[method],
        response_model=route.response_model,
        status_code=route.status_code,
        operation_id="public_app_" + endpoint.__name__,
        summary=route.summary,
        description=route.description,
    )


__all__ = ["operation_routes", "router"]
