"""Authenticated member capabilities for published apps: videos, uploads, pipelines.

Each route wraps an existing signed-in handler under
``authenticated_public_app_action``, pinning ``user`` to the confined Lodge
member principal (preserving their live project roles) and ``project_id`` to
the publication's project on Main. Anonymous visitors, invited guests, and
external identity-provider tokens cannot call these routes.
"""

from __future__ import annotations

import functools
import inspect
from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Response
from fastapi.routing import APIRoute
from sqlalchemy.exc import OperationalError

from backend.api import video as video_api
from backend.api.files import chunked_upload as chunked_upload_api
from backend.api.files import promote as file_promote_api
from backend.api.files import router as files_router
from backend.api.files import storyboard as storyboard_api
from backend.api.files import upload as file_upload_api
from backend.api.files import upload_checksums as upload_checksums_api
from backend.api.files import upload_finalization as upload_finalization_api
from backend.api.files import upload_session_list as upload_session_list_api
from backend.api.managed_pipelines import app_runs as pipeline_app_runs_api
from backend.api.public_apps.action_scope import PublicAppAction, authenticated_public_app_action
from backend.api.public_apps.caching import payload_encoder
from backend.api.public_apps.reads import PUBLIC_APP_PREFIX, public_path
from backend.api.public_apps.scope import NO_STORE_HEADERS, public_budget_exceeded
from backend.api.public_apps.wrapping import original_route
from backend.api.workspaces import app as app_workspaces_api
from backend.core.db.statement_budget import StatementBudgetExceeded, is_statement_timeout
from backend.core.middleware.library_context import personal_default_scope

router = APIRouter(prefix=PUBLIC_APP_PREFIX, tags=["public-apps"])
_ACTION = "lodge_public_action"
_PINNED = {"user", "project_id"}


def _member_signature(endpoint: Callable[..., Any]) -> inspect.Signature:
    signature = inspect.signature(endpoint, eval_str=True)
    parameters = [
        parameter.replace(kind=inspect.Parameter.KEYWORD_ONLY)
        for parameter in signature.parameters.values()
        if parameter.name not in _PINNED
    ]
    parameters.append(
        inspect.Parameter(
            _ACTION,
            inspect.Parameter.KEYWORD_ONLY,
            annotation=PublicAppAction,
            default=Depends(authenticated_public_app_action),
        )
    )
    return signature.replace(parameters=parameters, return_annotation=inspect.Signature.empty)


def _member_response(
    result: Any,
    *,
    encode: Callable[[Any], bytes],
    status_code: int,
) -> Response:
    if isinstance(result, Response):
        for name, value in NO_STORE_HEADERS.items():
            result.headers[name] = value
        return result
    if status_code == 204 and result is None:
        return Response(status_code=204, headers=NO_STORE_HEADERS)
    return Response(
        encode(result),
        status_code=status_code,
        media_type="application/json",
        headers=NO_STORE_HEADERS,
    )


def _handle_http_error(exc: HTTPException) -> HTTPException:
    code = 404 if exc.status_code in (401, 403, 404) else exc.status_code
    return HTTPException(
        code,
        "Not found." if code == 404 else exc.detail,
        headers={**(exc.headers or {}), **NO_STORE_HEADERS},
    )


def _variant(source: APIRoute) -> Callable[..., Any]:
    """Wrap a signed-in handler under the authenticated member's confined authority."""
    endpoint = source.endpoint
    signature = _member_signature(endpoint)
    encode = payload_encoder(source.response_model)
    status_code = source.status_code or 200

    if inspect.iscoroutinefunction(endpoint):

        @functools.wraps(endpoint)
        async def serve_async(**kwargs: Any) -> Response:
            action: PublicAppAction = kwargs.pop(_ACTION)
            kwargs.update(user=action.user, project_id=action.app.scope.project_id)
            try:
                with action.action_scope(), personal_default_scope():
                    result = await endpoint(**kwargs)
            except HTTPException as exc:
                raise _handle_http_error(exc) from exc
            except (OperationalError, StatementBudgetExceeded) as exc:
                if isinstance(exc, StatementBudgetExceeded) or is_statement_timeout(exc):
                    raise public_budget_exceeded() from exc
                raise
            return _member_response(result, encode=encode, status_code=status_code)

        wrapper: Any = serve_async
    else:

        @functools.wraps(endpoint)
        def serve(**kwargs: Any) -> Response:
            action: PublicAppAction = kwargs.pop(_ACTION)
            kwargs.update(user=action.user, project_id=action.app.scope.project_id)
            try:
                with action.action_scope(), personal_default_scope():
                    result = endpoint(**kwargs)
            except HTTPException as exc:
                raise _handle_http_error(exc) from exc
            except (OperationalError, StatementBudgetExceeded) as exc:
                if isinstance(exc, StatementBudgetExceeded) or is_statement_timeout(exc):
                    raise public_budget_exceeded() from exc
                raise
            return _member_response(result, encode=encode, status_code=status_code)

        wrapper = serve

    del wrapper.__wrapped__
    wrapper.__signature__ = signature
    return wrapper


# Authenticated Lodge member routes (method, source router, endpoint, signed-in path).
_ENDPOINTS: tuple[tuple[str, APIRouter, Callable[..., Any], str], ...] = (
    # Videos and video scrub storyboards.
    ("GET", video_api.router, video_api.list_videos, "/projects/{project_id}/videos"),
    ("GET", video_api.router, video_api.get_video, "/projects/{project_id}/videos/{video_id}"),
    (
        "GET",
        files_router,
        storyboard_api.read_storyboard,
        "/projects/{project_id}/files/{file_id}/storyboard",
    ),
    (
        "GET",
        files_router,
        storyboard_api.read_storyboard_sheet,
        "/projects/{project_id}/files/{file_id}/storyboard/{sheet}",
    ),
    # Resumable chunked uploads, direct file uploads, and promotion.
    (
        "GET",
        files_router,
        upload_finalization_api.upload_limits,
        "/projects/{project_id}/files/upload/limits",
    ),
    (
        "GET",
        files_router,
        upload_session_list_api.list_upload_sessions,
        "/projects/{project_id}/files/upload/sessions",
    ),
    (
        "POST",
        files_router,
        chunked_upload_api.create_upload_session,
        "/projects/{project_id}/files/upload/sessions",
    ),
    (
        "GET",
        files_router,
        chunked_upload_api.get_upload_session,
        "/projects/{project_id}/files/upload/sessions/{session_id}",
    ),
    (
        "GET",
        files_router,
        upload_checksums_api.upload_checksums,
        "/projects/{project_id}/files/upload/sessions/{session_id}/checksums",
    ),
    (
        "PUT",
        files_router,
        chunked_upload_api.upload_session_chunk,
        "/projects/{project_id}/files/upload/sessions/{session_id}/chunks/{chunk_index}",
    ),
    (
        "POST",
        files_router,
        upload_finalization_api.finalize_upload,
        "/projects/{project_id}/files/upload/sessions/{session_id}/finalize",
    ),
    (
        "DELETE",
        files_router,
        chunked_upload_api.abort_upload_session,
        "/projects/{project_id}/files/upload/sessions/{session_id}",
    ),
    (
        "POST",
        files_router,
        file_upload_api.upload_file_asset,
        "/projects/{project_id}/files/upload",
    ),
    (
        "POST",
        files_router,
        file_promote_api.promote_file_asset,
        "/projects/{project_id}/files/{file_id}/promote",
    ),
    # App-approved managed pipeline triggers and runs.
    (
        "GET",
        pipeline_app_runs_api.router,
        pipeline_app_runs_api.list_app_pipeline_triggers,
        "/projects/{project_id}/pipeline-triggers",
    ),
    (
        "POST",
        pipeline_app_runs_api.router,
        pipeline_app_runs_api.start_app_pipeline_run,
        "/projects/{project_id}/pipeline-triggers/{definition_id}/{trigger_key}/runs",
    ),
    (
        "GET",
        pipeline_app_runs_api.router,
        pipeline_app_runs_api.list_app_pipeline_runs,
        "/projects/{project_id}/pipeline-runs",
    ),
    (
        "GET",
        pipeline_app_runs_api.router,
        pipeline_app_runs_api.get_app_pipeline_run,
        "/projects/{project_id}/pipeline-runs/{run_id}",
    ),
    (
        "POST",
        pipeline_app_runs_api.router,
        pipeline_app_runs_api.cancel_app_pipeline_run,
        "/projects/{project_id}/pipeline-runs/{run_id}/cancel",
    ),
    # Project egress-allowlisted outbound fetch for authenticated members.
    (
        "POST",
        app_workspaces_api.router,
        app_workspaces_api.fetch_for_app,
        "/app-workspaces/fetch",
    ),
)


def member_capability_routes() -> list[dict[str, str]]:
    return [
        {
            "method": method,
            "path": public_path(source_path),
            "source_path": source_path,
        }
        for method, _source, _endpoint, source_path in _ENDPOINTS
    ]


for method, source, endpoint, source_path in _ENDPOINTS:
    route = original_route(source, endpoint, method)
    router.add_api_route(
        public_path(source_path),
        _variant(route),
        methods=[method],
        response_model=route.response_model,
        responses=route.responses,
        status_code=route.status_code,
        openapi_extra=route.openapi_extra,
        operation_id="public_app_" + endpoint.__name__,
        summary=route.summary,
        description=route.description,
    )


__all__ = ["_ENDPOINTS", "member_capability_routes", "router"]
