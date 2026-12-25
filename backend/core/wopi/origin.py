"""Shared resolvers for public WOPI-related origins.

Most WOPI routes need the browser-facing Lodge origin:

* The edit-session response embeds it in ``wopi_src`` by default so
  Collabora WOPI callbacks reach Lodge at the user-facing URL.
* The WOPI host returns it in ``PostMessageOrigin`` so Collabora
  knows which window is allowed to receive its ``postMessage`` events.

Host-native development sometimes needs separate origins for the
browser-facing Collabora iframe and server-to-server WOPI callbacks.
Keeping the helpers in one module rules out an "origin drift" bug
where the routes hand out subtly different origins (trailing slash
here, missing scheme there) -- Collabora silently drops postMessages
on origin mismatch and the symptom is "the editor loads but Save
Doesn't fire," which is a brutal class of bug to debug.
"""

from __future__ import annotations

from backend.config import settings


def public_origin() -> str:
    """Return the public Lodge origin (scheme + host + optional port)
    without a trailing slash. Localdev falls back to the Vite dev URL
    so a fresh checkout works without setting ``LODGE_FRONTEND_URL``."""
    frontend = settings.frontend_url or "http://localhost:5173"
    return frontend.rstrip("/")


def wopi_callback_origin() -> str:
    """Return the origin Collabora should call for WOPI requests."""
    return (settings.wopi_callback_origin or public_origin()).rstrip("/")


def collabora_public_origin() -> str:
    """Return the browser-facing Collabora origin.

    Production usually serves Collabora from Lodge's public origin under
    ``/collabora``. Host-native dev can point the iframe directly at the
    locally published sidecar, while WOPI callbacks use
    :func:`wopi_callback_origin`.
    """
    return (settings.collabora_public_origin or public_origin()).rstrip("/")
