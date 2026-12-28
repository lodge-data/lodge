"""Public app serving: publishing (signed in) and the public routes.

``publishing_router`` is the signed-in surface: publishing, revoking and access
settings under ``/app-workspaces``, and a project's external apps under
``/projects/{id}/external-apps``. ``public_router`` is everything a visitor
reaches, under ``/public-apps/{link or app id}``: the manifest and bundle of a
hosted app, the viewer, the governed ontology and network reads, authenticated
operation aliases, the live map stream and the hosted page's frame policy. See
``docs/api/public-apps.md`` for the security model.

A bearer token on a public route is an app credential: a guest/provider token
for reads or an exchanged, app-bound Lodge-user credential for operations.
No public route may depend on a Lodge credential, so such a
token can never be read as a Lodge session or API key: the routes are checked
when this module is imported, and the app does not start otherwise.
"""

from collections.abc import Callable, Iterator
from typing import Any

from fastapi import APIRouter
from fastapi.dependencies.models import Dependant
from fastapi.routing import APIRoute

from backend.api.auth import get_current_user
from backend.api.public_apps.access import router as access_router
from backend.api.public_apps.app_data import router as app_data_router
from backend.api.public_apps.badge import router as badge_router
from backend.api.public_apps.builds import router as builds_router
from backend.api.public_apps.documents import router as documents_router
from backend.api.public_apps.external_apps import router as external_apps_router
from backend.api.public_apps.guest_apps_routes import router as guest_apps_router
from backend.api.public_apps.guest_apps_sign_in import router as guest_apps_sign_in_router
from backend.api.public_apps.guest_google_routes import router as guest_google_router
from backend.api.public_apps.guest_password_routes import router as guest_password_router
from backend.api.public_apps.guest_routes import router as guest_router
from backend.api.public_apps.manifest import router as manifest_router
from backend.api.public_apps.member_capabilities import router as member_capabilities_router
from backend.api.public_apps.network import router as network_router
from backend.api.public_apps.ontology import router as ontology_router
from backend.api.public_apps.operations import router as operations_router
from backend.api.public_apps.organization_sessions import router as organization_sessions_router
from backend.api.public_apps.publication_badge import router as publication_badge_router
from backend.api.public_apps.publication_subdomain import (
    router as publication_subdomain_router,
)
from backend.api.public_apps.publishing import router as app_publishing_router
from backend.api.public_apps.realtime import router as realtime_router
from backend.api.public_apps.source_routes import router as source_requests_router
from backend.api.public_apps.value_breakdown import router as value_breakdown_router
from backend.api.public_apps.value_history import router as value_history_router
from backend.api.public_apps.value_source import router as value_source_router
from backend.api.public_apps.viewer import router as viewer_router

#: Dependencies that read a Lodge credential from the request.
LODGE_CREDENTIAL_DEPENDENCIES: tuple[Callable[..., Any], ...] = (get_current_user,)


def _calls(dependant: Dependant) -> Iterator[Callable[..., Any] | None]:
    for dependency in dependant.dependencies:
        yield dependency.call
        yield from _calls(dependency)


def assert_no_lodge_credentials(router: APIRouter) -> None:
    """Refuse a public route that depends, at any depth, on a Lodge credential."""

    for route in router.routes:
        if not isinstance(route, APIRoute):
            continue
        reading = [
            call for call in _calls(route.dependant) if call in LODGE_CREDENTIAL_DEPENDENCIES
        ]
        if reading:
            raise RuntimeError(
                f"Public route {route.path} depends on a Lodge credential; a bearer token "
                "there is an app user's token and must never be read as one."
            )


public_router = APIRouter()
# The reads and the viewer first: ``/public-apps/{token}`` must not shadow
# them, and ``/public-apps/frame-ancestors`` is not a link. Nor is
# ``/public-apps/guest-apps/{org}``, an organization's Apps page sign-in.
public_router.include_router(guest_apps_sign_in_router)
public_router.include_router(ontology_router)
public_router.include_router(documents_router)
public_router.include_router(value_source_router)
public_router.include_router(value_breakdown_router)
public_router.include_router(value_history_router)
public_router.include_router(operations_router)
public_router.include_router(member_capabilities_router)
public_router.include_router(network_router)
public_router.include_router(realtime_router)
public_router.include_router(viewer_router)
public_router.include_router(guest_google_router)
public_router.include_router(guest_apps_router)
public_router.include_router(guest_router)
public_router.include_router(guest_password_router)
public_router.include_router(badge_router)
public_router.include_router(manifest_router)
assert_no_lodge_credentials(public_router)

publishing_router = APIRouter()
publishing_router.include_router(app_publishing_router)
publishing_router.include_router(publication_badge_router)
publishing_router.include_router(publication_subdomain_router)
publishing_router.include_router(builds_router)
publishing_router.include_router(app_data_router)
publishing_router.include_router(access_router)
publishing_router.include_router(external_apps_router)
publishing_router.include_router(source_requests_router)
# Signed-in: exchanges a member's Lodge session for one hosted app's credential.
publishing_router.include_router(organization_sessions_router)

__all__ = [
    "LODGE_CREDENTIAL_DEPENDENCIES",
    "assert_no_lodge_credentials",
    "public_router",
    "publishing_router",
]
