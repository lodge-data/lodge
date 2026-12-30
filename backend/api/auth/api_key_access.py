"""Scope and mutation boundaries for API-key requests."""

from __future__ import annotations

import re

from fastapi import HTTPException, Request, status

from backend.api.public_contract import match_public_operation
from backend.core.auth.base import AuthUser
from backend.core.auth.scopes import BRANCH_MERGE_DENIED, BRANCH_MERGE_SCOPE

# ``POST /entities/page`` carries a cohort body for the hand-written SDK. It
# shares the GET operation's name, so it cannot join the generated contract,
# but it is the same reviewed read and needs the same scope.
_UNPUBLISHED_KEY_OPERATIONS = {
    ("POST", "/api/ontology/entities/page"): frozenset({"read:entities"}),
}
# Uploading a record's picture is part of editing the record. Only entities: the same
# route serves every asset kind, and those keep their pictures to signed-in people.
_ENTITY_PICTURE = re.compile(r"/api/assets/entity/[0-9a-fA-F-]{36}/avatar")
_ENTITY_PICTURE_SCOPES = frozenset({"write:entities"})


def _unpublished_scopes(method: str, path: str) -> frozenset[str] | None:
    if method == "POST" and _ENTITY_PICTURE.fullmatch(path):
        return _ENTITY_PICTURE_SCOPES
    return _UNPUBLISHED_KEY_OPERATIONS.get((method, path))


def enforce_api_key_operation_boundary(user: AuthUser, request: Request) -> None:
    """Require reviewed operations and explicit scopes for every API key."""

    method = request.method.upper()
    path = getattr(getattr(request, "url", None), "path", "")
    # The router has resolved the route by the time a dependency runs; its
    # parameters pin the request to one manifest entry.
    scope = getattr(request, "scope", None) or {}
    operation = match_public_operation(method, path, scope.get("path_params"))
    required = (
        set(operation["scopes"]) if operation is not None else _unpublished_scopes(method, path)
    )
    if required is not None:
        missing = sorted(required - set(user.granted_scopes or []))
        if missing == [BRANCH_MERGE_SCOPE]:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=BRANCH_MERGE_DENIED)
        if missing:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"API key is missing required scopes: {missing}.",
            )
        return
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="This operation is not available to API keys.",
    )


def require_branch_merge_permission(user: AuthUser) -> None:
    """Refuse an API-key merge unless the key was granted ``merge:branches``.

    Browser sessions (``granted_scopes is None``) keep the UI's authority. Every
    programmatic principal needs the explicit grant, whether or not the route is
    in the public manifest. The merge implementation also enforces this grant
    directly so another reviewed entry point cannot omit it.
    """

    if user.granted_scopes is not None and BRANCH_MERGE_SCOPE not in user.granted_scopes:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=BRANCH_MERGE_DENIED)


def api_key_requested_via(user: AuthUser) -> dict[str, str] | None:
    """The audit record of the key behind a request, or ``None`` for a session."""

    if user.api_key_id is None:
        return None
    return {
        "channel": "api_key",
        "api_key_id": str(user.api_key_id),
        "principal_kind": user.principal_kind,
        "principal_id": user.user_id,
    }


def merge_requested_via(user: AuthUser) -> dict[str, str] | None:
    """Record a browser operator separately from a delegated merge request."""
    if user.principal_kind == "user" and user.granted_scopes is None and user.api_key_id is None:
        return {"channel": "session", "principal_kind": "user", "principal_id": user.user_id}
    return api_key_requested_via(user)


__all__ = [
    "api_key_requested_via",
    "enforce_api_key_operation_boundary",
    "merge_requested_via",
    "require_branch_merge_permission",
]
