"""Branch-safe lifecycle mutations for registered project assets."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any, Literal

from sqlmodel import Session

from backend.core.ontology.branch_scope import (
    current_project_branch_id,
    visible_scoped_row_or_none,
)
from backend.core.ontology.branch_visibility import is_main_owned
from backend.models.base import utcnow
from backend.models.knowledge.entities import ARCHIVE_REASON_USER
from backend.modules.assets import AssetKind, get_kind, model_for
from backend.modules.project_branches.copy_on_write import (
    ensure_working_copy,
    record_branch_deletion,
    record_working_copy_change,
)

AssetLifecycleAction = Literal["archive", "restore", "delete", "restore_deleted"]


@dataclass(frozen=True)
class AssetLifecycleResult:
    asset: Any
    changed: bool
    action: AssetLifecycleAction
    logical_asset_id: uuid.UUID


def apply_asset_lifecycle(
    session: Session,
    *,
    kind: AssetKind,
    asset_id: uuid.UUID,
    project_id: uuid.UUID,
    action: AssetLifecycleAction,
    actor_id: uuid.UUID | None,
) -> AssetLifecycleResult:
    """Apply a reversible lifecycle change in the checked-out branch.

    ``delete`` is a retention-aware soft delete when the asset model exposes
    ``deleted_at``. Other registered assets are archived instead. Physical
    branch storage is purged only by the branch-delete/merge worker, which has
    the complete blob, Iceberg, and child-row cleanup inventory.
    """

    module = get_kind(kind)
    model = model_for(kind)
    original = visible_scoped_row_or_none(session, model, asset_id)
    if original is None:
        raise LookupError("Asset not found")
    if getattr(original, "project_id", None) != project_id:
        raise LookupError("Asset not found")

    logical_asset_id = original.id
    asset = original
    if current_project_branch_id() is not None:
        if not hasattr(original, "project_branch_id"):
            raise ValueError(f"{module.display_name} does not support project branches")
        if is_main_owned(original, session) and getattr(original, "archived_at", None) is not None:
            if action == "archive":
                return AssetLifecycleResult(original, False, action, logical_asset_id)
            if action == "delete":
                record_branch_deletion(
                    session,
                    original,
                    resource_kind=kind.value,
                    display_name=str(getattr(original, module.name_column, module.display_name)),
                    extra_details={"lifecycle_action": action},
                    actor_id=actor_id,
                )
                return AssetLifecycleResult(original, False, action, logical_asset_id)
        asset = ensure_working_copy(
            session,
            original,
            resource_kind=kind.value,
            display_name=str(getattr(original, module.name_column, module.display_name)),
            actor_id=actor_id,
        )

    changed = _apply_state(asset, action)
    if changed:
        session.add(asset)
        if kind == AssetKind.ENTITY and current_project_branch_id() is None:
            _settle_foreign_link_tombstone(session, asset, actor_id=actor_id)
    # Inside a branch the branch change *is* the deletion: it hides the row for
    # this branch and is what merge replays against Main. So a delete records
    # one even when the state field did not move -- an asset already archived
    # on Main would otherwise report a successful delete, record nothing, and
    # leave Main's row standing after the merge. Reversible actions stay
    # conditional; re-archiving something already archived is a genuine no-op.
    if current_project_branch_id() is not None and (changed or action == "delete"):
        record_working_copy_change(
            session,
            asset,
            resource_kind=kind.value,
            display_name=str(getattr(asset, module.name_column, module.display_name)),
            change_type="deleted" if action == "delete" else "updated",
            details={"lifecycle_action": action},
            actor_id=actor_id,
        )
    return AssetLifecycleResult(
        asset=asset,
        changed=changed,
        action=action,
        logical_asset_id=logical_asset_id,
    )


def _settle_foreign_link_tombstone(
    session: Session, entity: Any, *, actor_id: uuid.UUID | None
) -> None:
    """Keep other projects' links into a Main entity resolving after an archive or restore.

    Archiving an entity that other projects link to tombstones it, so their
    links read "deleted record" with its reason; restoring it lifts the
    tombstone. A branch's archive reaches Main when the branch merges. The
    archive is flushed before the probe, so the row lock serializes the check
    with a concurrent cross-project link to this entity.
    """

    from backend.modules.ontology.foreign_inbound import (
        inbound_links_for_entities,
        lift_foreign_link_tombstone,
        retire_with_foreign_links,
    )

    session.flush()
    if entity.archived_at is None:
        lift_foreign_link_tombstone(session, entity.id)
    elif inbound_links_for_entities(session, [entity.id]):
        retire_with_foreign_links(session, [entity.id], actor_id=actor_id)


def _record_archive_reason(asset: Any, *, archived: bool) -> None:
    """Say a person archived the row, for assets that keep the reason (entities).

    A merge's own archive is told apart from this one, so undoing the merge
    never restores something a person archived.
    """

    if hasattr(asset, "archived_reason"):
        asset.archived_reason = ARCHIVE_REASON_USER if archived else None


def _apply_state(asset: Any, action: AssetLifecycleAction) -> bool:
    if action in {"archive", "restore"}:
        if not hasattr(asset, "archived_at"):
            raise ValueError("Asset does not support archive/restore")
        desired = utcnow() if action == "archive" else None
        if (asset.archived_at is None) == (desired is None):
            return False
        asset.archived_at = desired
        _record_archive_reason(asset, archived=desired is not None)
        return True

    if not hasattr(asset, "deleted_at"):
        if action == "restore_deleted":
            raise ValueError("Asset does not support deleted-state restore")
        if not hasattr(asset, "archived_at"):
            raise ValueError("Asset does not support delete or archive")
        if asset.archived_at is not None:
            return False
        asset.archived_at = utcnow()
        _record_archive_reason(asset, archived=True)
        return True

    desired = utcnow() if action == "delete" else None
    if (asset.deleted_at is None) == (desired is None):
        return False
    asset.deleted_at = desired
    return True


__all__ = ["AssetLifecycleAction", "AssetLifecycleResult", "apply_asset_lifecycle"]
