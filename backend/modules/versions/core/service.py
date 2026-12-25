"""CRUD service for the asset-version storage layer.

Public API:

- :func:`create_version` — stamp a new snapshot of an asset.
  The database assigns the next ``version_number``. Callers pass the opaque snapshot dict; this
  module doesn't know or care about its shape.
- :func:`list_versions` — newest-first page of summaries for one
  asset.
- :func:`count_versions` — exact count for pagination.
- :func:`get_version` — read one version by its primary key.
- :func:`get_version_by_number` — read by ``(kind, id, version_number)``.
- :func:`latest_version` — one-row shortcut for "give me the most
  recent snapshot", used by the downstream drift / diff helpers.

Numbering is serialized in the database so restricted older snapshots
cannot cause duplicate numbers for writers who cannot read them.
"""

from __future__ import annotations

import json
import uuid
from typing import Any, Optional

from sqlmodel import Session, col, func, select

from backend.models.assets.versions import AssetVersion
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind, model_for


class AssetVersionError(Exception):
    """Base for asset-version service errors."""


class AssetVersionNotFoundError(AssetVersionError):
    """Raised when a version lookup doesn't resolve. Endpoints
    translate to 404."""


def _kind_value(kind: AssetKind | str) -> str:
    """Normalize to the canonical string form.

    ``AssetKind`` values are already strings (``StrEnum``), but
    accepting the enum directly keeps the service API friendly to
    typed callers. We reject any non-registered string so a typo
    from a hand-written caller can't poison the column.
    """
    if isinstance(kind, AssetKind):
        return kind.value
    # Will raise ValueError on unknown string — let the caller see
    # the original value in the error.
    return AssetKind(kind).value


def _tenant_id_from_asset(
    session: Session,
    *,
    kind: AssetKind,
    asset_id: uuid.UUID,
) -> uuid.UUID | None:
    model = model_for(kind)
    asset = session.get(model, asset_id)
    if asset is None:
        return None
    asset_tenant_id = getattr(asset, "tenant_id", None)
    if asset_tenant_id is not None:
        return asset_tenant_id
    project_id = getattr(asset, "project_id", None)
    if project_id is None:
        return None
    project = session.get(Project, project_id)
    return project.tenant_id if project is not None else None


def create_version(
    session: Session,
    asset_kind: AssetKind | str,
    asset_id: uuid.UUID,
    snapshot: dict[str, Any],
    *,
    label: Optional[str] = None,
    actor_id: Optional[uuid.UUID] = None,
    tenant_id: Optional[uuid.UUID] = None,
) -> AssetVersion:
    """Insert a new version row. Caller owns the outer transaction.

    ``snapshot`` is stored as-is; callers are expected to have
    already validated / serialized it (pydantic model_dump, ORM
    row → dict, etc.). We fail fast on a non-JSON-serializable
    value here rather than letting the error surface at
    ``session.commit()`` in the caller's own code — the caller's
    stack will be confusing (DataError from the DB layer) and
    the bug is theirs, not the ORM's.
    """
    try:
        json.dumps(snapshot)
    except (TypeError, ValueError) as exc:
        raise ValueError(
            f"snapshot is not JSON-serializable: {exc}. Convert "
            "datetime/Decimal/UUID/etc. to strings before passing."
        ) from exc

    kind = _kind_value(asset_kind)
    kind_enum = AssetKind(kind)

    asset_tenant_id = _tenant_id_from_asset(session, kind=kind_enum, asset_id=asset_id)
    if tenant_id is None:
        from backend.core.middleware.tenant_context import get_tenant_id

        tenant_id = get_tenant_id()
    if tenant_id is None:
        tenant_id = asset_tenant_id
    elif asset_tenant_id is not None and tenant_id != asset_tenant_id:
        raise ValueError("asset version tenant_id does not match asset")

    row = AssetVersion(
        asset_kind=kind,
        asset_id=asset_id,
        snapshot=snapshot,
        label=(label.strip() or None) if label else None,
        created_by=actor_id,
        tenant_id=tenant_id,
    )
    session.add(row)
    session.flush()
    return row


def list_versions(
    session: Session,
    asset_kind: AssetKind | str,
    asset_id: uuid.UUID,
    *,
    limit: int = 50,
    offset: int = 0,
) -> list[AssetVersion]:
    """Return versions newest-first. Includes the snapshot blob —
    the API layer projects to :class:`AssetVersionSummary` when
    rendering a timeline."""
    kind = _kind_value(asset_kind)
    stmt = (
        select(AssetVersion)
        .where(col(AssetVersion.asset_kind) == kind)
        .where(col(AssetVersion.asset_id) == asset_id)
        .order_by(col(AssetVersion.version_number).desc())
        .limit(limit)
        .offset(offset)
    )
    return list(session.scalars(stmt).all())


def count_versions(
    session: Session,
    asset_kind: AssetKind | str,
    asset_id: uuid.UUID,
) -> int:
    kind = _kind_value(asset_kind)
    stmt = (
        select(func.count())
        .select_from(AssetVersion)
        .where(col(AssetVersion.asset_kind) == kind)
        .where(col(AssetVersion.asset_id) == asset_id)
    )
    return int(session.execute(stmt).scalar_one())


def get_version(session: Session, version_id: uuid.UUID) -> AssetVersion:
    """Return the version row by its own primary key. Raises
    :class:`AssetVersionNotFoundError` when missing."""
    row = session.get(AssetVersion, version_id)
    if row is None:
        raise AssetVersionNotFoundError(f"Version {version_id} not found")
    return row


def get_version_by_number(
    session: Session,
    asset_kind: AssetKind | str,
    asset_id: uuid.UUID,
    version_number: int,
) -> AssetVersion:
    """Return a version by ``(kind, id, number)``. Raises
    :class:`AssetVersionNotFoundError` when the triple doesn't
    resolve — useful for restore endpoints that take the
    human-readable version number from a URL."""
    kind = _kind_value(asset_kind)
    stmt = (
        select(AssetVersion)
        .where(col(AssetVersion.asset_kind) == kind)
        .where(col(AssetVersion.asset_id) == asset_id)
        .where(col(AssetVersion.version_number) == version_number)
    )
    row = session.scalars(stmt).one_or_none()
    if row is None:
        raise AssetVersionNotFoundError(f"Version {version_number} of {kind}/{asset_id} not found")
    return row


def latest_version(
    session: Session,
    asset_kind: AssetKind | str,
    asset_id: uuid.UUID,
) -> Optional[AssetVersion]:
    """Return the newest version for the asset, or ``None`` when
    no versions exist. Used by drift / diff helpers that compare
    the current asset state to its most recent snapshot."""
    kind = _kind_value(asset_kind)
    stmt = (
        select(AssetVersion)
        .where(col(AssetVersion.asset_kind) == kind)
        .where(col(AssetVersion.asset_id) == asset_id)
        .order_by(col(AssetVersion.version_number).desc())
        .limit(1)
    )
    return session.scalars(stmt).one_or_none()


__all__ = [
    "AssetVersionError",
    "AssetVersionNotFoundError",
    "count_versions",
    "create_version",
    "get_version",
    "get_version_by_number",
    "latest_version",
    "list_versions",
]
