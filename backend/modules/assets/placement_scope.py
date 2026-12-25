"""Restrict workspace queries to the assets placed in some folders.

A placement is keyed by the logical asset, so the physical rows that stand for
it in the current view are the logical row itself and any branch copy the
change ledger links to it.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from functools import cached_property
from typing import Any

import sqlalchemy as sa

_PLACEMENTS = sa.table(
    "asset_folder_placements",
    sa.column("project_id", sa.Uuid),
    sa.column("asset_kind", sa.Text),
    sa.column("logical_asset_id", sa.Uuid),
    sa.column("folder_id", sa.Uuid),
    sa.column("trashed_at", sa.DateTime(timezone=True)),
    sa.column("trash_root", sa.Boolean),
    sa.column("purged_at", sa.DateTime(timezone=True)),
)
_CHANGES = sa.table(
    "project_branch_changes",
    sa.column("project_id", sa.Uuid),
    sa.column("resource_kind", sa.Text),
    sa.column("resource_id", sa.Uuid),
    sa.column("logical_resource_id", sa.Uuid),
)


def folder_descendants(project_id: uuid.UUID, root_id: uuid.UUID) -> sa.CTE:
    """Visible live descendants, without crossing into a personal collection."""
    folders = sa.table(
        "asset_folders",
        sa.column("id", sa.Uuid),
        sa.column("parent_id", sa.Uuid),
        sa.column("project_id", sa.Uuid),
        sa.column("kind", sa.Text),
        sa.column("trashed_at", sa.DateTime(timezone=True)),
        sa.column("purged_at", sa.DateTime(timezone=True)),
    )
    live = [
        folders.c.project_id == project_id,
        folders.c.trashed_at.is_(None),
        folders.c.purged_at.is_(None),
    ]
    tree = sa.select(folders.c.id).where(*live, folders.c.id == root_id).cte(recursive=True)
    return tree.union(
        sa.select(folders.c.id)
        .join(tree, folders.c.parent_id == tree.c.id)
        .where(*live, folders.c.kind != "personal")
    )


@dataclass(frozen=True)
class PlacementScope:
    """Which placements a listing covers.

    ``folder_id`` limits to one folder's direct contents. ``trash`` selects the
    top-level items of the trash instead of live items. With neither, every live
    item of the project qualifies. ``descendants`` includes visible live child
    folders while keeping personal collections separate.
    """

    project_id: uuid.UUID
    folder_id: uuid.UUID | None = None
    trash: bool = False
    descendants: bool = False

    @cached_property
    def _folder_tree(self) -> sa.CTE:
        assert self.folder_id is not None
        return folder_descendants(self.project_id, self.folder_id)

    def _conditions(self) -> list[sa.ColumnElement[bool]]:
        conditions: list[sa.ColumnElement[bool]] = [
            _PLACEMENTS.c.project_id == self.project_id,
            _PLACEMENTS.c.purged_at.is_(None),
        ]
        if self.trash:
            conditions.append(_PLACEMENTS.c.trash_root.is_(True))
        else:
            conditions.append(_PLACEMENTS.c.trashed_at.is_(None))
        if self.folder_id is not None:
            if self.descendants:
                tree = self._folder_tree
                conditions.append(_PLACEMENTS.c.folder_id.in_(sa.select(tree.c.id)))
            else:
                conditions.append(_PLACEMENTS.c.folder_id == self.folder_id)
        return conditions

    def _physical_ids(self, kind: str | None) -> sa.Subquery:
        """(asset_kind, id) of every physical row standing for a placed asset."""
        conditions = self._conditions()
        if kind is not None:
            conditions.append(_PLACEMENTS.c.asset_kind == kind)
        logical = sa.select(
            _PLACEMENTS.c.asset_kind.label("asset_kind"),
            _PLACEMENTS.c.logical_asset_id.label("id"),
        ).where(*conditions)
        copies = (
            sa.select(_PLACEMENTS.c.asset_kind, _CHANGES.c.resource_id)
            .select_from(
                _CHANGES.join(
                    _PLACEMENTS,
                    sa.and_(
                        _CHANGES.c.project_id == _PLACEMENTS.c.project_id,
                        _CHANGES.c.resource_kind == _PLACEMENTS.c.asset_kind,
                        _CHANGES.c.logical_resource_id == _PLACEMENTS.c.logical_asset_id,
                    ),
                )
            )
            .where(*conditions, _CHANGES.c.resource_id != _CHANGES.c.logical_resource_id)
        )
        return sa.union_all(logical, copies).subquery()

    def kind_predicate(self, kind: str, id_column: Any) -> sa.ColumnElement[bool]:
        """Rows of one kind whose ``id_column`` is placed in scope."""
        ids = self._physical_ids(kind)
        return id_column.in_(sa.select(ids.c.id))

    def row_predicate(self, kind_column: Any, id_column: Any) -> sa.ColumnElement[bool]:
        """Rows of a mixed-kind relation that are placed in scope."""
        ids = self._physical_ids(None)
        return sa.tuple_(kind_column, id_column).in_(sa.select(ids.c.asset_kind, ids.c.id))
