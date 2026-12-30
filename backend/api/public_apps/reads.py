"""The declaration of one public read, and how it is registered.

A public read is a signed-in read handler served to the visitors of a published
app under ``/public-apps/{token}``. Its public path is its signed-in path with
the project removed (``/projects/{project_id}`` as a prefix, ``/{project_id}``
as a segment): the publication names the project, so a visitor never does.

Each read is declared once, here or in a sibling catalogue (``ontology``,
``network``), and the hosted page's bridge receives every declaration in the
manifest (``public_read_routes``) so it can map a signed-in path onto the
public one without a list of its own.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

from fastapi import APIRouter
from fastapi.routing import APIRoute

from backend.api.public_apps.type_limits import TypeRule
from backend.api.public_apps.wrapping import PublicGuard, original_route, public_variant

PUBLIC_APP_PREFIX = "/public-apps/{token}"
_PROJECT_PREFIX = "/projects/{project_id}"
_PROJECT_SEGMENT = re.compile(r"/\{project_id\}(?=/|$)")


def public_path(source_path: str, rename: Mapping[str, str] | None = None) -> str:
    """``source_path`` without its project, path parameters renamed by ``rename``."""

    path = source_path.removeprefix(_PROJECT_PREFIX)
    path = _PROJECT_SEGMENT.sub("", path)
    for old, new in (rename or {}).items():
        path = re.sub(r"\{" + re.escape(old) + r"(:[a-z]+)?\}", r"{" + new + r"\1}", path)
    return path


@dataclass(frozen=True)
class PublicRead:
    """One public read and the signed-in route it serves.

    ``source_path`` is the signed-in path under ``/api``, as the SDK and the
    embedded network pane request it. ``body`` names the request-body parameter
    of a read-only POST: such a read is served twice, as the POST and as a GET
    whose body arrives in ``q``. ``pin_body_project`` replaces the body's
    ``project_id`` with the publication's. ``fixed`` holds handler parameters a
    visitor may not choose. ``method`` declares a bodyless POST for the
    reviewed viewer-owned analysis cancellation control. ``rename`` renames
    path parameters that would
    collide with the public prefix. ``guard`` adds a check the signed-in route
    does not need. ``cached`` serves the read through the viewer read cache
    (``viewer_read_cache``); a cached read's inputs must all be in
    ``viewer_read_cache.READ_INPUTS``, which its contract test proves.
    """

    source_path: str
    source: APIRouter
    endpoint: Callable[..., Any]
    operation_id: str
    method: Literal["GET", "POST"] = "GET"
    body: str | None = None
    #: Top-level response fields withheld from visitors.
    omit: tuple[str, ...] = ()
    pin_body_project: bool = False
    fixed: Mapping[str, Any] = field(default_factory=dict)
    rename: Mapping[str, str] = field(default_factory=dict)
    guard: PublicGuard | None = None
    cached: bool = False
    #: How an open link's visitors are confined to the types the app reads. A read
    #: without a rule cannot be, and is refused to them (``type_limits``).
    types: TypeRule | None = None

    @property
    def path(self) -> str:
        return public_path(self.source_path, self.rename)

    @property
    def methods(self) -> tuple[str, ...]:
        return ("GET", "POST") if self.body is not None else (self.method,)

    @property
    def source_method(self) -> str:
        return "POST" if self.body is not None else self.method


def source_route(read: PublicRead) -> APIRoute:
    """The signed-in route ``read`` serves: its POST when it has a body."""

    return original_route(read.source, read.endpoint, read.source_method)


def register_reads(
    router: APIRouter,
    reads: Iterable[PublicRead],
    *,
    dependencies: Sequence[Any] | None = None,
) -> None:
    """Register every read of ``reads`` on ``router`` (prefixed ``PUBLIC_APP_PREFIX``).

    ``dependencies`` are the signed-in router's own route dependencies (the
    network graph layer), which a handler served on its own would lose.
    """

    for read in reads:
        source = source_route(read)
        for method in read.methods:
            operation_id = read.operation_id + ("_post" if method == "POST" else "")
            router.add_api_route(
                read.path,
                public_variant(
                    source,
                    body_param=read.body,
                    query_body=method == "GET",
                    omit=read.omit,
                    pin_body_project=read.pin_body_project,
                    fixed=read.fixed,
                    rename=read.rename,
                    guard=read.guard,
                    cached_read=read.operation_id if read.cached else None,
                    type_rule=read.types,
                ),
                methods=[method],
                response_model=source.response_model,
                responses=source.responses,
                summary=source.summary,
                description=source.description,
                operation_id=operation_id,
                name=operation_id,
                dependencies=list(dependencies or ()),
            )


def read_routes(reads: Iterable[PublicRead]) -> list[dict[str, str]]:
    """The manifest entries of ``reads``: method, public path, signed-in path."""

    return [
        {"method": method, "path": read.path, "source_path": read.source_path}
        for read in reads
        for method in read.methods
    ]


__all__ = [
    "PUBLIC_APP_PREFIX",
    "PublicGuard",
    "PublicRead",
    "public_path",
    "read_routes",
    "register_reads",
    "source_route",
]
