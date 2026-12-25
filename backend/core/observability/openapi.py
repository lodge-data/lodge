"""Custom FastAPI OpenAPI schema generation.

FastAPI builds a default schema that covers request/response
shapes via Pydantic models and marks ``Depends(...)`` as a
dependency. What it does NOT document out of the box:

1. ``securitySchemes``: which headers/cookies callers present to
   authenticate. Lodge accepts a session cookie (browser
   flow, set by ``/api/auth/login``) and a bearer API key
   (``Authorization: Bearer exk_...``). An
   external integrator reading the spec needs both documented.
2. Default ``security`` requirement applied to every
   authenticated route. Without this, the generated spec makes
   every endpoint look unauthenticated — misleading for anyone
   generating a client SDK.

We wrap ``app.openapi()`` with a post-processing hook that
injects both of those once, memoized on the app instance so
the first request isn't slower than subsequent ones.

The hook is idempotent on repeat calls and safe to run inside a
test fixture that probes the spec.
"""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI
from fastapi.openapi.utils import get_openapi

from backend.core.auth.viewer_principal import PUBLIC_APP_PATH_PREFIX

_API_KEY_SCHEME_NAME = "ApiKeyBearer"
_SESSION_COOKIE_SCHEME_NAME = "SessionCookie"

# Paths that legitimately DO NOT require authentication — the
# spec should advertise them as open. Keep this short and
# explicit; every other route is documented as requiring one
# of the two security schemes. Matched as startswith so nested
# sub-resources inherit.
#
# Exported (public name) so the snapshot test imports the same
# list rather than duplicating it. Adding a new public endpoint
# = add the prefix here once; the test follows.
UNAUTHENTICATED_PREFIXES: tuple[str, ...] = (
    "/healthz/",
    "/api/auth/login",
    "/api/auth/refresh",
    "/api/oidc/login",
    "/api/oidc/callback",
    # /api/objects/{token} is a capability-URL endpoint (the
    # signed token IS the credential); no auth dependency.
    "/api/objects/",
    # /api/media/{token} is a playback capability URL for one audio or
    # video file; the signed token is the credential.
    "/api/media/",
    # /api/public-apps/{token}/... are a published app's capability URLs: the
    # link token is the credential and no session or key is read.
    PUBLIC_APP_PATH_PREFIX,
)

# The externally-published API surface. ``scripts/generate_openapi.py --surface published``
# filters the committed ``docs/openapi.json`` (served on docs.lodgelabs.ai)
# to these prefixes, per the stability taxonomy in ``docs/api/README.md``:
# the stable prefixes plus the capabilities the API guides document. Lives
# here, next to ``UNAUTHENTICATED_PREFIXES``, so the snapshot test can
# assert every published prefix still matches at least one live route —
# a router remount must not silently drop an endpoint a guide teaches.
# When adding a prefix, add or update the guide that teaches it.
PUBLIC_PATH_PREFIXES: tuple[str, ...] = (
    # Stable, per the versioning taxonomy.
    "/api/auth",
    "/api/api-keys",
    "/api/scim",
    "/api/projects",
    "/api/documents",
    "/api/tables",
    "/api/graphql",
    # Documented capabilities with their own guides.
    "/api/service-accounts",
    "/api/webhook-subscriptions",
    "/api/webhook-deliveries",
    "/api/external-triggers",
    "/api/embeds",
    "/api/share-links",
    "/api/public-apps",
    # Publishing and harvest surfaces the interop matrix teaches.
    "/api/publications",
    "/api/oai",
    "/api/ontology/entity-sources",
    "/api/ontology/operation-runs/comparison",
    "/api/ontology/operational-runtime",
)

# str.startswith loops over a tuple in C, so membership plus one startswith
# replaces a Python-level loop over every prefix for every path.
_PUBLIC_EXACT = frozenset(PUBLIC_PATH_PREFIXES)
_PUBLIC_SLASH = tuple(prefix + "/" for prefix in PUBLIC_PATH_PREFIXES)


def path_is_published(path: str) -> bool:
    """True when ``path`` belongs to the externally-published surface.

    Prefixes match on path-segment boundaries, unlike the raw startswith
    match above: ``/api/tables-internal`` is not under ``/api/tables``.
    """

    return path in _PUBLIC_EXACT or path.startswith(_PUBLIC_SLASH)


def _build_security_schemes() -> dict[str, Any]:
    return {
        _API_KEY_SCHEME_NAME: {
            "type": "http",
            "scheme": "bearer",
            "bearerFormat": "LodgeApiKey",
            "description": (
                "Personal or service-account API key. Issue via the admin "
                "UI (Admin → API Keys or Admin → Service Accounts). The "
                "token has shape `exk_<48-hex>`. Pass as "
                "`Authorization: Bearer exk_...`."
            ),
        },
        _SESSION_COOKIE_SCHEME_NAME: {
            "type": "apiKey",
            "in": "cookie",
            "name": "access_token",
            "description": (
                "Session cookie set by `POST /api/auth/login`. Used by the "
                "web UI. Expiry + refresh are handled transparently by "
                "the browser flow; external integrators should prefer "
                "the bearer API key instead."
            ),
        },
    }


def _path_requires_auth(path: str) -> bool:
    for prefix in UNAUTHENTICATED_PREFIXES:
        if path.startswith(prefix):
            return False
    return True


def configure_openapi(app: FastAPI) -> None:
    """Install a custom OpenAPI generator on ``app`` that injects
    security schemes + per-path security requirements.

    Safe to call exactly once at app construction. The generator
    memoizes on ``app.openapi_schema`` so repeated reads of
    ``/api/openapi.json`` don't re-run.
    """

    def custom_openapi() -> dict[str, Any]:
        if app.openapi_schema:
            return app.openapi_schema
        schema = get_openapi(
            title=app.title,
            version=app.version,
            description=app.description,
            routes=app.routes,
            contact=app.contact,
            license_info=app.license_info,
        )
        # Inject top-level securitySchemes. ``components`` may
        # or may not already exist depending on whether any
        # Pydantic schemas were registered — defensive init.
        components = schema.setdefault("components", {})
        components["securitySchemes"] = _build_security_schemes()

        # Apply per-path security. Each route can accept EITHER
        # a bearer API key OR a session cookie — expressed as
        # two separate requirement objects in the array (OR
        # semantics at the OpenAPI level).
        either_scheme = [
            {_API_KEY_SCHEME_NAME: []},
            {_SESSION_COOKIE_SCHEME_NAME: []},
        ]
        for path, operations in schema.get("paths", {}).items():
            if not _path_requires_auth(path):
                continue
            for op in operations.values():
                if not isinstance(op, dict):
                    continue
                # Don't stomp an explicit per-operation security
                # override — respect whatever the endpoint
                # author declared.
                op.setdefault("security", either_scheme)

        app.openapi_schema = schema
        return schema

    app.openapi = custom_openapi  # type: ignore[method-assign]
