"""Serve an existing signed-in read handler to the visitors of a public app.

The public routes do not fork any query: each one is the signed-in handler
itself, called with

* ``user`` replaced by the viewer's own principal, a guest or the anonymous
  reader of an open link (``core.auth.viewer_principal``), and
* ``project_id`` confined to the publication's project and the source projects
  its owners approved: omitted, it is the publication's own, and any other
  project is refused exactly as a missing one is,

inside the publication's read scope (its tenant, Main, public disclosure). The
handler keeps every check it already makes; the principal and the scope decide
what those checks admit. A refusal that would reveal a gate (401, 403) becomes
the uniform 404, and the result becomes a cacheable public response.

``public_variant(..., query_body=True)`` accepts a read-only POST as a GET whose
JSON body travels base64url-encoded in ``q``, so browsers and CDNs can cache it.
A body that names a project has it confined the same way
(``pin_body_project``), and a read may add a ``guard`` the signed-in route does
not need, run in the same scope before the handler.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import functools
import inspect
import json
import logging
import types
import typing
import uuid
from collections.abc import Callable, Mapping
from typing import Any

from fastapi import Depends, HTTPException, Query, Request, Response
from fastapi.routing import APIRoute, APIRouter
from pydantic import BaseModel, ValidationError
from sqlalchemy.exc import OperationalError, ProgrammingError

from backend.api.deps import get_session
from backend.api.public_apps import viewer_read_cache
from backend.api.public_apps.caching import PayloadEncoder, payload_encoder, public_response
from backend.api.public_apps.scope import (
    NO_STORE_HEADERS,
    PublicAppRequest,
    admitted_public_app,
    public_app_project_id,
    public_app_reader,
    public_budget_exceeded,
    public_not_found,
    readable_project,
)
from backend.api.public_apps.type_limits import TypeLimit, TypeRule, type_limit
from backend.core.db.statement_budget import StatementBudgetExceeded, is_statement_timeout
from backend.modules.public_apps.media_scope import reading_project
from backend.modules.public_apps.type_reads import (
    PendingTypeReads,
    pending_type_reads,
    write_type_reads,
)

logger = logging.getLogger(__name__)

#: Server-side upper bound for ``q`` on GET (kept generous for compatibility
#: with older clients; nginx's default 8 KiB header buffer caps real URLs, so
#: ``publicAppBridge.ts`` promotes only ``q`` <= 4_096 chars to GET and sends
#: larger reads as POST).
MAX_QUERY_BODY_CHARS = 16_384
#: Runs inside the publication's read scope before the handler: raise to refuse.
#: It is given the project the read resolved to: the publication's own, or a source
#: project its owners approved. A check on "the project" must check that one.
PublicGuard = Callable[[PublicAppRequest, Mapping[str, Any], uuid.UUID], None]

_APP_PARAM = "lodge_public_app"
_REQUEST_PARAM = "lodge_public_request"
#: The project a read runs against, for handlers that take no ``project_id`` of their own.
_PROJECT_PARAM = "lodge_public_project"


def original_route(router: APIRouter, endpoint: Callable[..., Any], method: str) -> APIRoute:
    """The signed-in route serving ``endpoint`` for ``method``."""

    for route in router.routes:
        if isinstance(route, APIRoute) and route.endpoint is endpoint and method in route.methods:
            return route
    raise LookupError(f"{method} route for {endpoint.__qualname__} is not registered")


def _body_model(annotation: Any) -> type[BaseModel]:
    """The request-body model of a parameter annotated ``Model``, ``Model | None`` or
    ``Annotated[..., Body()]``."""

    candidates = [annotation]
    while candidates:
        current = candidates.pop()
        if typing.get_origin(current) is typing.Annotated:
            candidates.append(typing.get_args(current)[0])
        elif typing.get_origin(current) in (typing.Union, types.UnionType):
            candidates.extend(typing.get_args(current))
        elif isinstance(current, type) and issubclass(current, BaseModel):
            return current
    raise TypeError(f"{annotation!r} names no request-body model")


_Q_DESCRIPTION = (
    "The JSON request body of the equivalent POST, base64url-encoded without "
    "padding. Encode the body canonically (sorted keys, no whitespace) so equal "
    "reads share one cache entry."
)


def _query_body(model: type[BaseModel], *, required: bool) -> Callable[..., BaseModel | None]:
    def parse(q: str) -> BaseModel:
        try:
            raw = base64.urlsafe_b64decode(q + "=" * (-len(q) % 4))
            return model.model_validate(json.loads(raw))
        except (binascii.Error, ValueError, UnicodeDecodeError, RecursionError) as exc:
            detail = (
                exc.errors(include_url=False, include_context=False, include_input=False)
                if isinstance(exc, ValidationError)
                else "q is not valid"
            )
            raise HTTPException(status_code=422, detail=detail) from exc

    def decode_required(
        q: str = Query(max_length=MAX_QUERY_BODY_CHARS, description=_Q_DESCRIPTION),
    ) -> BaseModel:
        return parse(q)

    def decode_optional(
        q: str | None = Query(
            default=None, max_length=MAX_QUERY_BODY_CHARS, description=_Q_DESCRIPTION
        ),
    ) -> BaseModel | None:
        return None if q is None else parse(q)

    return decode_required if required else decode_optional


def public_failure(exc: HTTPException) -> HTTPException:
    """A refusal as a visitor sees it: a gate (401, 403, 404) is the uniform 404."""
    if exc.status_code in (401, 403, 404):
        return public_not_found()
    return HTTPException(
        status_code=exc.status_code,
        detail=exc.detail,
        headers={**(exc.headers or {}), **NO_STORE_HEADERS},
    )


def budget_failure(exc: Exception) -> Exception:
    """A read cut off by its database budget, as the retryable 503; anything else as is."""
    if isinstance(exc, StatementBudgetExceeded) or is_statement_timeout(exc):
        return public_budget_exceeded()
    return exc


def _public_signature(
    endpoint: Callable[..., Any],
    *,
    body_param: str | None,
    query_body: bool,
    fixed: Mapping[str, Any],
    rename: Mapping[str, str],
) -> inspect.Signature:
    # Evaluated here: FastAPI would resolve string annotations against this
    # module, not the handler's.
    signature = inspect.signature(endpoint, eval_str=True)
    unknown = (set(fixed) | set(rename)) - set(signature.parameters)
    if unknown:
        raise TypeError(f"{endpoint.__qualname__} has no parameter {sorted(unknown)}")
    parameters = []
    for parameter in signature.parameters.values():
        if parameter.name in fixed:
            continue
        if parameter.name == "user":
            parameter = parameter.replace(default=Depends(public_app_reader))
        elif parameter.name == "project_id":
            parameter = parameter.replace(default=Depends(public_app_project_id), annotation=Any)
        elif parameter.name == body_param and query_body:
            model = _body_model(parameter.annotation)
            required = parameter.default is inspect.Parameter.empty
            parameter = parameter.replace(
                annotation=model if required else model | None,
                default=Depends(_query_body(model, required=required)),
            )
        if parameter.name in rename:
            parameter = parameter.replace(name=rename[parameter.name])
        parameters.append(parameter.replace(kind=inspect.Parameter.KEYWORD_ONLY))
    if "project_id" not in signature.parameters:
        # A read with no project parameter (an entity's picture) still runs against
        # the project the visitor named, so its guard can check that one.
        parameters.append(
            inspect.Parameter(
                _PROJECT_PARAM,
                inspect.Parameter.KEYWORD_ONLY,
                default=Depends(public_app_project_id),
                annotation=Any,
            )
        )
    parameters.append(
        inspect.Parameter(
            _APP_PARAM,
            inspect.Parameter.KEYWORD_ONLY,
            default=Depends(admitted_public_app),
            annotation=PublicAppRequest,
        )
    )
    if "request" not in signature.parameters:
        parameters.append(
            inspect.Parameter(_REQUEST_PARAM, inspect.Parameter.KEYWORD_ONLY, annotation=Request)
        )
    return signature.replace(parameters=parameters, return_annotation=inspect.Signature.empty)


def _pinned_body(body: Any, app: PublicAppRequest) -> Any:
    """``body`` naming a project the app reads, or refused as a missing project is."""

    if body is None:
        return None
    if "project_id" not in type(body).model_fields:
        raise TypeError(f"{type(body).__name__} has no project_id to pin")
    return body.model_copy(update={"project_id": readable_project(app, body.project_id)})


def public_result(
    app: PublicAppRequest,
    request: Request,
    result: Any,
    *,
    encode: PayloadEncoder,
    omit: tuple[str, ...],
) -> Any:
    """A handler's result as the public response: withheld fields removed, then encoded."""
    if omit and isinstance(result, dict):
        result = {key: value for key, value in result.items() if key not in omit}
    return public_response(request, result, encode=encode, signed_in=app.requires_sign_in)


def _build(
    endpoint: Callable[..., Any],
    encode: PayloadEncoder,
    *,
    body_param: str | None,
    query_body: bool,
    omit: tuple[str, ...],
    pin_body_project: bool,
    fixed: Mapping[str, Any],
    rename: Mapping[str, str],
    guard: PublicGuard | None,
    cached_read: str | None,
    type_rule: TypeRule | None,
) -> Any:
    if pin_body_project and body_param is None:
        raise TypeError(f"{endpoint.__qualname__}: pin_body_project needs a body parameter")
    signature = _public_signature(
        endpoint, body_param=body_param, query_body=query_body, fixed=fixed, rename=rename
    )
    restore = {new: old for old, new in rename.items()}

    def respond(app: PublicAppRequest, request: Request, result: Any) -> Any:
        return public_result(app, request, result, encode=encode, omit=omit)

    def prepare(
        kwargs: dict[str, Any],
    ) -> tuple[PublicAppRequest, Request, dict[str, Any], uuid.UUID]:
        app = kwargs.pop(_APP_PARAM)
        request = kwargs.pop(_REQUEST_PARAM, None) or kwargs["request"]
        named = kwargs.pop(_PROJECT_PARAM, None)
        call = {restore.get(name, name): value for name, value in kwargs.items()}
        call.update(fixed)
        project = call.get("project_id", named)
        if pin_body_project and body_param is not None:
            call[body_param] = _pinned_body(call.get(body_param), app)
            if call[body_param] is not None:
                project = call[body_param].project_id
        return app, request, call, project

    def check(
        app: PublicAppRequest,
        call: dict[str, Any],
        project: uuid.UUID,
        limit: TypeLimit | None,
    ) -> None:
        if limit is not None:
            limit.admit(call)
        if guard is not None:
            guard(app, call, project)

    def admit(
        app: PublicAppRequest,
        request: Request,
        call: dict[str, Any],
        project: uuid.UUID,
        limit: TypeLimit | None,
    ) -> tuple[viewer_read_cache.ViewerRead | None, Any]:
        """Check the read, then find it in the cache; runs in the read scope.

        Returns where to store the computed response and the stored one: a hit
        needs no storing, so at most one of the two is set.
        """
        check(app, call, project, limit)
        if cached_read is None:
            return None, None
        try:
            with get_session() as session:
                entry = viewer_read_cache.open_read(
                    session, app, read=cached_read, call=call, project_id=project
                )
        except ProgrammingError:
            # The journal is not installed yet (a release ahead of its migration).
            logger.warning("Hosted-app read cache unavailable; computing", exc_info=True)
            return None, None
        if entry is None:
            return None, None
        hit = viewer_read_cache.cached_response(entry, request)
        return (None, hit) if hit is not None else (entry, None)

    def finish(
        app: PublicAppRequest,
        request: Request,
        entry: viewer_read_cache.ViewerRead | None,
        result: Any,
        hit: bool,
    ) -> Any:
        response = respond(app, request, result)
        if cached_read is None or hit:
            return response
        if entry is None or not isinstance(response, Response):
            return viewer_read_cache.with_outcome(response, viewer_read_cache.UNCACHEABLE)
        response = viewer_read_cache.store_after_response(entry, response)
        return viewer_read_cache.with_outcome(response, viewer_read_cache.MISS)

    def unrecorded(
        app: PublicAppRequest, call: dict[str, Any], project: uuid.UUID | None
    ) -> PendingTypeReads | None:
        # Hosted publications only: the app data page lists them per App Workspace.
        if app.scope.app_workspace_id is None or project is None:
            return None
        return pending_type_reads(
            publication_id=app.scope.publication_id,
            tenant_id=app.scope.tenant_id,
            project_id=project,
            call=call,
        )

    if inspect.iscoroutinefunction(endpoint):

        @functools.wraps(endpoint)
        async def serve_async(**kwargs: Any) -> Any:
            app, request, call, project = prepare(kwargs)
            with app.read_scope(), reading_project(project):
                try:
                    limit = type_limit(app, type_rule, project)
                    if guard is None and cached_read is None and limit is None:
                        entry, hit = None, None
                    else:
                        entry, hit = await asyncio.to_thread(
                            admit, app, request, call, project, limit
                        )
                    result = hit if hit is not None else await endpoint(**call)
                    if limit is not None and hit is None:
                        result = await asyncio.to_thread(limit.result, result)
                except HTTPException as exc:
                    raise public_failure(exc) from exc
                except (OperationalError, StatementBudgetExceeded) as exc:
                    raise budget_failure(exc) from exc
            pending = unrecorded(app, call, project)
            if pending is not None:
                await asyncio.to_thread(write_type_reads, pending)
            return finish(app, request, entry, result, hit is not None)

        wrapper: Any = serve_async
    else:

        @functools.wraps(endpoint)
        def serve(**kwargs: Any) -> Any:
            app, request, call, project = prepare(kwargs)
            with app.read_scope(), reading_project(project):
                try:
                    limit = type_limit(app, type_rule, project)
                    entry, hit = admit(app, request, call, project, limit)
                    result = hit if hit is not None else endpoint(**call)
                    if limit is not None and hit is None:
                        result = limit.result(result)
                except HTTPException as exc:
                    raise public_failure(exc) from exc
                except (OperationalError, StatementBudgetExceeded) as exc:
                    raise budget_failure(exc) from exc
            pending = unrecorded(app, call, project)
            if pending is not None:
                write_type_reads(pending)
            return finish(app, request, entry, result, hit is not None)

        wrapper = serve
    # ``functools.wraps`` copies ``__wrapped__``, which FastAPI would follow back
    # to the signed-in signature; the public one must be the only one it sees.
    del wrapper.__wrapped__
    wrapper.__signature__ = signature
    return wrapper


def public_variant(
    route: APIRoute,
    *,
    body_param: str | None = None,
    query_body: bool = False,
    omit: tuple[str, ...] = (),
    pin_body_project: bool = False,
    fixed: Mapping[str, Any] | None = None,
    rename: Mapping[str, str] | None = None,
    guard: PublicGuard | None = None,
    cached_read: str | None = None,
    type_rule: TypeRule | None = None,
) -> Any:
    """``route``'s handler as a public read.

    ``body_param`` names its request body; with ``query_body`` the body arrives
    base64url-encoded in ``q`` (the GET form of a read-only POST), and with
    ``pin_body_project`` its ``project_id`` is replaced by the publication's.
    ``omit`` names top-level response fields a visitor is not shown, ``fixed``
    handler parameters a visitor may not choose, ``rename`` path parameters
    renamed in the public path, and ``guard`` a check run before the handler,
    given the project the read resolved to (the publication's or an approved source).
    ``cached_read`` names a read served through the viewer read cache
    (``viewer_read_cache``): its computation is reused, per viewer, while every input
    it reads is unchanged. ``type_rule`` is how the read is confined to the entity types an
    open link gives out (``type_limits``); without it such a link refuses the read.
    """

    return _build(
        route.endpoint,
        payload_encoder(route.response_model),
        body_param=body_param,
        query_body=query_body,
        omit=omit,
        pin_body_project=pin_body_project,
        fixed=fixed or {},
        rename=rename or {},
        guard=guard,
        cached_read=cached_read,
        type_rule=type_rule,
    )


__all__ = [
    "MAX_QUERY_BODY_CHARS",
    "original_route",
    "budget_failure",
    "public_failure",
    "public_result",
    "public_variant",
]
