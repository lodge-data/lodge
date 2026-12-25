"""Whether a record's access is still being classified, for readers that can wait.

A record hold hides a record from other transactions while the access worker
classifies it: a new record, or one whose own rule inputs changed. Every other
record keeps serving its committed requirement while access is recomputed
(migration 0888). A reader that finds an asset missing can ask here whether a
hold is the reason, and wait instead of treating the asset as gone. This calls
the same SQL function the ``lodge_access_record_hold`` policy uses.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable

from sqlalchemy import text
from sqlmodel import Session

from backend.core.db.lock_contention import error_chain
from backend.modules.assets import AssetKind

# What lodge_private.assert_complete_access_operations raises (SQLSTATE 55000)
# when a record an operation reads is held because its classification is not
# known yet.
CLASSIFICATION_APPLYING = "Input access classification is still applying"


def held_ids(
    session: Session, kind: AssetKind, asset_ids: Iterable[str | uuid.UUID]
) -> set[uuid.UUID]:
    """The assets among ``asset_ids`` that a record hold hides right now."""
    ids = list(dict.fromkeys(str(asset_id) for asset_id in asset_ids))
    if not ids:
        return set()
    return set(
        session.execute(
            text(
                "SELECT held FROM lodge_access_held_ids(:kind) held "
                "WHERE held = ANY(CAST(:ids AS uuid[]))"
            ),
            {"kind": kind.value, "ids": ids},
        ).scalars()
    )


def asset_held(session: Session, kind: AssetKind, asset_ids: Iterable[str | uuid.UUID]) -> bool:
    """True while a record hold hides any of these assets."""
    return bool(held_ids(session, kind, asset_ids))


def table_held(session: Session, table_ids: Iterable[str | uuid.UUID]) -> bool:
    """True while a record hold hides any of these tables."""
    return asset_held(session, AssetKind.DATATABLE, table_ids)


def datatable_ids(assets: Iterable[object]) -> list[str]:
    """The datatable ids that asset references name, sorted and without repeats."""
    return sorted(
        {
            str(asset["asset_id"])
            for asset in assets
            if isinstance(asset, dict)
            and asset.get("asset_kind") == AssetKind.DATATABLE.value
            and asset.get("asset_id")
        }
    )


def classification_still_applying(exc: BaseException) -> bool:
    """Whether a read was refused only because a record it reads is still held.

    Matching the message as well as SQLSTATE 55000 keeps any other
    prerequisite-state error a failure: a caller that waits on this retries
    until the condition clears, and a hold always clears once the worker
    classifies the record.
    """
    for error in error_chain(exc):
        original = getattr(error, "orig", None)
        diagnostics = getattr(original, "diag", None)
        if (
            getattr(original, "pgcode", None) == "55000"
            and getattr(diagnostics, "message_primary", None) == CLASSIFICATION_APPLYING
        ):
            return True
    return False
