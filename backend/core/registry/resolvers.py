"""Resolver and label helpers for workspace modules.

Lives in its own module so workspace registration files can import it
without triggering the asset/workspace registry's own load — the asset
registry imports the workspace files, which would otherwise create a
cycle when those files reach back into the registry for these helpers.
"""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING, Any, Callable, Optional

from backend.core.authz.resolver import resolve_project_authz

if TYPE_CHECKING:
    from sqlmodel import Session

    from backend.core.auth.base import AuthUser


PUBLISH_CHECKPOINT_LABEL = "publish-checkpoint"


ProjectResolver = Callable[["Session", uuid.UUID, "AuthUser"], uuid.UUID]


def make_project_resolver(
    model_loader: Callable[[], type],
    detail_404: str,
    asset_kind: str,
    required_capability: str = "project.read",
    post_access: Optional[Callable[[Any, "AuthUser"], None]] = None,
) -> ProjectResolver:
    """Build a project resolver that loads, 404s, verifies access, and
    optionally runs a per-workspace post-access check.

    Each workspace's resolver follows the same shape: fetch the row on the
    caller's governed session, raise 404 if it is missing or hidden, verify
    the project capability, return ``project_id``. The publication
    workspace adds a personal-visibility check after the access check;
    ``post_access`` lets that workspace plug in without copying the
    boilerplate.
    """

    def resolve(s: "Session", workspace_id: uuid.UUID, user: "AuthUser") -> uuid.UUID:
        from fastapi import HTTPException, status

        from backend.core.ontology.branch_scope import visible_scoped_row_or_none

        model = model_loader()
        row = visible_scoped_row_or_none(s, model, workspace_id)
        if row is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=detail_404)
        authz = resolve_project_authz(s, row.project_id, user)
        if authz is None or not authz.can(required_capability):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=detail_404)
        # The row came from the caller's governed session, so row-level
        # security already hid it if the caller may not read it. Re-reading by
        # id refuses an ungoverned connection instead of trusting its view.
        from backend.modules.assets import AssetKind
        from backend.modules.permissions.data_access.record_admission import visible_ids

        if row.id not in visible_ids(s, row.project_id, AssetKind(asset_kind), [row.id]):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=detail_404)
        if post_access is not None:
            post_access(row, user)
        return row.project_id

    return resolve
