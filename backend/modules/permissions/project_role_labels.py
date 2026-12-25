"""Project-role labels exposed to product surfaces.

The storage layer still carries the legacy ``viewer/editor/admin`` roles.
Product-facing project membership now has two meanings: ``member`` and
``admin``. Keep the translation centralized so old rows remain readable
without leaking the legacy labels into assignment UI.
"""

from __future__ import annotations

from typing import Literal

PUBLIC_PROJECT_ROLES: tuple[str, ...] = ("member", "admin")
PublicProjectRole = Literal["member", "admin"]


def public_project_role(storage_role: str | None) -> PublicProjectRole | None:
    if storage_role is None:
        return None
    return "admin" if storage_role == "admin" else "member"


def storage_project_role(public_or_storage_role: str) -> str | None:
    if public_or_storage_role == "admin":
        return "admin"
    if public_or_storage_role in {"member", "viewer", "editor"}:
        return "viewer"
    return None
