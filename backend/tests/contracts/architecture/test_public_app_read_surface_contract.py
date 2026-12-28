"""Sacred contract: a published app's anonymous reads are reviewed signed-in reads.

The public reads are registered from ``PUBLIC_READS`` (``catalog``) rather than
by decorators, so the surface inventory cannot see them directly. This contract
closes that gap: every one must serve a signed-in route that is itself in the
inventory with a project-access requirement, at the signed-in path it declares,
run as the public principal on the publication's project, and be a read (GET,
or a reviewed read-only POST).
"""

from __future__ import annotations

import inspect
import json
from pathlib import Path

from fastapi.params import Depends as DependsParam
from fastapi.routing import APIRoute

from backend.api.public_apps.action_scope import authenticated_public_app_action
from backend.api.public_apps.catalog import PUBLIC_READS
from backend.api.public_apps.documents import router as documents_router
from backend.api.public_apps.member_capabilities import _ENDPOINTS as _MEMBER_ENDPOINTS
from backend.api.public_apps.member_capabilities import router as member_capabilities_router
from backend.api.public_apps.network import router as network_router
from backend.api.public_apps.ontology import router as ontology_router
from backend.api.public_apps.operations import _ENDPOINTS
from backend.api.public_apps.operations import router as operation_router
from backend.api.public_apps.reads import PUBLIC_APP_PREFIX, public_path, source_route
from backend.api.public_apps.scope import (
    admitted_public_app,
    public_app_project_id,
    public_app_reader,
)
from backend.api.public_apps.wrapping import original_route

_REPO = Path(__file__).resolve().parents[4]
_INVENTORY = json.loads((Path(__file__).with_name("api_surface_inventory.json")).read_text())
#: Signed-in reads whose own decorator is ``@router.post`` but whose handler only reads.
_READ_ONLY_POSTS = {
    "/ontology/dependencies",
    "/ontology/entities/page",
    "/ontology/entities/batch",
    "/ontology/entities/relationships/batch",
    "/ontology/entities/timeseries-snapshot/batch",
    "/ontology/identifiers/resolve",
    "/ontology/relationships/traverse",
    "/network/geo/region-select",
    "/network/geo/structures",
    "/network/geo/tracks",
    "/network/geo/object-states",
    "/network/geo/object-state-history",
}
#: The one public control writes only the signed requesting viewer's analysis job.
_PRIVATE_ANALYSIS_CANCEL = "/network/graph/binary/artifact-requests/{request_id}/cancel"
#: Mints a viewer-bound playback URL for one project audio or video file. It
#: writes nothing; the URL is admitted again on every byte range it redeems.
_FILE_PLAYBACK_GRANT = "/projects/{project_id}/files/{file_id}/media-url"
#: Project-gating requirements a signed-in source route may declare.
_PROJECT_GATES = {"project_access", "project_role"}
#: Public reads whose source reads no project data at all, with the reason.
_PROJECT_FREE_READS = {
    "/network/geo/regions/{kind}": (
        "bundled public-domain boundary files (Natural Earth), the same for every project"
    ),
}


def test_authenticated_operation_aliases_keep_reviewed_source_authorization() -> None:
    for method, source_router, endpoint in _ENDPOINTS:
        source = original_route(source_router, endpoint, method)
        entry = _INVENTORY[_inventory_key(source_router, source, method)]
        assert _PROJECT_GATES & set(entry["requirements"]), entry
        alias = next(
            route
            for route in operation_router.routes
            if isinstance(route, APIRoute)
            and route.path == PUBLIC_APP_PREFIX + "/ontology" + source.path
            and method in route.methods
        )
        parameters = inspect.signature(alias.endpoint).parameters
        assert not {"user", "project_id", "app_workspace_id"}.intersection(parameters)
        assert any(
            dependency.call is authenticated_public_app_action
            for dependency in alias.dependant.dependencies
        ), alias.path


def test_authenticated_member_capability_aliases_keep_reviewed_source_authorization() -> None:
    from backend.main import app

    mounted = {
        (method, route.endpoint): route.path.removeprefix("/api")
        for route in app.routes
        if isinstance(route, APIRoute)
        for method in route.methods
    }
    for method, source_router, endpoint, source_path in _MEMBER_ENDPOINTS:
        source = original_route(source_router, endpoint, method)
        entry = _INVENTORY[_inventory_key(source_router, source, method)]
        assert _PROJECT_GATES & set(entry["requirements"]), entry
        assert mounted.get((method, source.endpoint)) == source_path, (
            f"{method} {source_path} != {mounted.get((method, source.endpoint))}"
        )
        alias = next(
            route
            for route in member_capabilities_router.routes
            if isinstance(route, APIRoute)
            and route.path == PUBLIC_APP_PREFIX + public_path(source_path)
            and method in route.methods
        )
        parameters = inspect.signature(alias.endpoint).parameters
        assert not {"user", "project_id"}.intersection(parameters)
        assert any(
            dependency.call is authenticated_public_app_action
            for dependency in alias.dependant.dependencies
        ), alias.path


def _inventory_key(source_router, route: APIRoute, method: str) -> str:
    endpoint = inspect.unwrap(route.endpoint)
    module = Path(inspect.getsourcefile(endpoint) or "").resolve().relative_to(_REPO)
    path = route.path.removeprefix(source_router.prefix)
    return f"{module.as_posix()}:{endpoint.__name__}:{method.lower()}:{path}"


def _mounted_path(read) -> str:
    """The signed-in path of ``read``'s source route under ``/api``."""

    from backend.main import app

    source = source_route(read)
    for route in app.routes:
        if isinstance(route, APIRoute) and route.endpoint is source.endpoint:
            if read.source_method in route.methods:
                path = route.path.removeprefix("/api")
                for name, value in read.fixed.items():
                    path = path.replace("{" + name + "}", str(value))
                return path
    raise AssertionError(f"{read.source_path}: source route is not mounted")


def test_every_public_read_serves_an_inventoried_project_gated_route() -> None:
    failures = []
    for read in PUBLIC_READS:
        source = source_route(read)
        key = _inventory_key(read.source, source, read.source_method)
        entry = _INVENTORY.get(key)
        if entry is None:
            failures.append(f"{read.path}: {key} is not in the inventory")
            continue
        if not _PROJECT_GATES & set(entry["requirements"]) and (
            read.source_path not in _PROJECT_FREE_READS
        ):
            failures.append(f"{read.path}: {key} is not project-gated")
        if read.source_method == "POST" and read.source_path not in _READ_ONLY_POSTS | {
            _PRIVATE_ANALYSIS_CANCEL,
            _FILE_PLAYBACK_GRANT,
        }:
            failures.append(f"{read.path}: POST {key} is not a reviewed read-only POST")
        if _mounted_path(read) != read.source_path:
            failures.append(
                f"{read.path}: declares {read.source_path}, mounted at {_mounted_path(read)}"
            )
    assert not failures, "\n".join(failures)


def test_public_reads_run_as_the_publication_principal_on_its_project() -> None:
    registered = [
        route
        for router in (ontology_router, network_router, documents_router)
        for route in router.routes
        if isinstance(route, APIRoute)
    ]
    assert len(registered) == sum(len(read.methods) for read in PUBLIC_READS)
    for route in registered:
        assert route.path.startswith(PUBLIC_APP_PREFIX + "/")
        assert route.methods <= {"GET", "POST"}, route.path
        parameters = inspect.signature(route.endpoint).parameters
        assert isinstance(parameters["user"].default, DependsParam)
        assert parameters["user"].default.dependency is public_app_reader
        if "project_id" in parameters:
            assert parameters["project_id"].default.dependency is public_app_project_id
        assert parameters["lodge_public_app"].default.dependency is admitted_public_app


def test_a_read_whose_body_names_a_project_has_it_pinned() -> None:
    """A body ``project_id`` is the visitor's to send and the server's to replace."""

    for read in PUBLIC_READS:
        if read.body is None:
            continue
        model = source_route(read).body_field
        fields = getattr(getattr(model, "type_", None), "model_fields", {}) if model else {}
        if "project_id" in fields:
            assert read.pin_body_project, f"{read.path}: body project_id is not pinned"


def test_public_analysis_cancel_retains_the_signed_owner_boundary() -> None:
    from backend.api.network.graph_artifact_requests import (
        _authorized_request,
        cancel_graph_artifact_request,
    )

    controls = [read for read in PUBLIC_READS if read.source_path == _PRIVATE_ANALYSIS_CANCEL]
    assert len(controls) == 1 and controls[0].source_method == "POST"
    assert source_route(controls[0]).endpoint is cancel_graph_artifact_request
    guard = inspect.getsource(_authorized_request)
    assert 'request.variant == "analysis"' in guard
    assert "assert_analysis_request_owner(session, request)" in guard
    assert "_authorized_request" in inspect.getsource(cancel_graph_artifact_request)


def test_public_playback_grant_is_admitted_like_file_bytes_on_mint_and_every_range() -> None:
    """A hosted app's playback URL is held to the file admission its bytes get.

    The mint runs the same guard as ``/files/{file_id}/content``, and redeeming
    a URL an app minted repeats that admission for every byte range, so an
    app viewer who loses access stops at the next range request.
    """
    from backend.api import media as media_api
    from backend.api.files.media import create_media_url
    from backend.api.public_apps.documents import public_file_content, public_file_playback

    by_path = {read.source_path: read for read in PUBLIC_READS}
    grant = by_path[_FILE_PLAYBACK_GRANT]
    content = by_path["/projects/{project_id}/files/{file_id}/content"]
    assert grant.source_method == "POST" and grant.body is None
    assert source_route(grant).endpoint is create_media_url
    assert grant.guard is public_file_playback
    assert content.guard is public_file_content
    assert "admit_public_file(" in inspect.getsource(public_file_content)
    assert "public_file_content(" in inspect.getsource(public_file_playback)
    redeem = inspect.getsource(media_api._admitted_stream)
    assert "current_public_app_request()" in redeem
    assert "admit_public_file(" in redeem
