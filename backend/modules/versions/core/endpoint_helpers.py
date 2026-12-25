"""Shared helpers for version endpoints.

The per-kind diff endpoints all follow the same shape: fetch both versions by id,
verify each one's ``asset_id`` + ``asset_kind`` match the URL's
asset, run the diff, and shape the response. Keeping one helper
avoids three-way drift when the response shape evolves (e.g.
adding ``captured_at`` to the summary blocks).
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import HTTPException
from sqlmodel import Session

from backend.modules.assets import AssetKind
from backend.modules.versions.core.diff import diff_snapshots, diff_to_dict
from backend.modules.versions.core.service import AssetVersionNotFoundError, get_version


def build_version_diff_response(
    session: Session,
    *,
    asset_id: uuid.UUID,
    kind: AssetKind,
    before_id: uuid.UUID,
    after_id: uuid.UUID,
) -> dict[str, Any]:
    """Fetch, validate, and diff two snapshots of the same asset.

    Raises :class:`HTTPException` 404 if either version doesn't
    exist or if either version's ``asset_id`` / ``asset_kind``
    disagrees with the URL — prevents cross-asset or cross-kind
    URL-swap attacks.
    """
    try:
        before = get_version(session, before_id)
        after = get_version(session, after_id)
    except AssetVersionNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e

    expected_kind = kind.value
    for version in (before, after):
        if version.asset_id != asset_id or version.asset_kind != expected_kind:
            raise HTTPException(status_code=404, detail="Version not found")

    try:
        diff = diff_snapshots(before.snapshot, after.snapshot)
    except ValueError as e:
        # Snapshot recursion depth exceeded — corrupt JSONB, not a
        # well-formed recorder payload.
        raise HTTPException(status_code=422, detail=str(e)) from e

    return {
        "before": {
            "id": str(before.id),
            "version_number": before.version_number,
            "label": before.label,
        },
        "after": {
            "id": str(after.id),
            "version_number": after.version_number,
            "label": after.label,
        },
        "diff": diff_to_dict(diff),
    }


__all__ = ["build_version_diff_response"]
