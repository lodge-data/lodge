"""Bounded ORM cache for entities reused by tabular materialization."""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterable

from sqlalchemy.orm import object_session
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import current_project_branch_id
from backend.models.knowledge.entities import Entity
from backend.models.project_branches import ProjectBranchChange
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.ontology.identity_resolution.revisions.merged_members import (
    resolution_merged_member_ids,
)
from backend.modules.ontology.operations.object_state import ensure_branch_entity
from backend.modules.ontology.tabular_mapping.common import _tenant_filter, mapped_property_names
from backend.modules.ontology.tabular_mapping.replacement import visible_mapping

_LOAD_BATCH_SIZE = 5_000


class ExistingEntityCache(dict[uuid.UUID, Entity]):
    """Load prior entities in bounded windows instead of hydrating the table.

    Large materializations retain compact ``row_key -> entity_id`` contribution
    references for the full run. Only the entities needed by the current write
    batch are ORM-loaded. Once that batch is flushed, the window is detached
    and released so a resume cannot grow to one ORM object per completed row.
    """

    def __init__(
        self,
        session: Session,
        *,
        project_id: uuid.UUID,
        tenant_id: uuid.UUID | None,
        initial: dict[uuid.UUID, Entity] | None = None,
        release_windows: bool,
    ) -> None:
        self._session = session
        self._project_id = project_id
        self._tenant_id = tenant_id
        super().__init__(initial or {})
        self._release_windows = release_windows
        self._window_ids: set[uuid.UUID] = set()
        self._pinned_ids: set[uuid.UUID] = set(self)
        self._merged_member_ids: set[uuid.UUID] = set()
        self._window_merged_member_ids: set[uuid.UUID] = set()
        self._pinned_merged_member_ids: set[uuid.UUID] = set()
        self._owner_property_names: dict[uuid.UUID, frozenset[str]] = {}
        self._owner_mappings: dict[uuid.UUID, TabularOntologyMapping | None] = {}
        self._taken_over: dict[uuid.UUID, bool] = {}
        self._note_resolution_merged(self.items())
        self._pinned_merged_member_ids.update(self._merged_member_ids)

    def owner_property_names(self, mapping_id: uuid.UUID | None) -> frozenset[str]:
        """The property names an owning mapping declares, read once per run."""

        if mapping_id is None:
            return frozenset()
        names = self._owner_property_names.get(mapping_id)
        if names is None:
            owner = self.owner_mapping(mapping_id)
            names = frozenset(mapped_property_names(owner.mapping_config if owner else None))
            self._owner_property_names[mapping_id] = names
        return names

    def owner_mapping(self, mapping_id: uuid.UUID | None) -> TabularOntologyMapping | None:
        """Resolve a visible owner once per materialization, including branch copies."""
        if mapping_id is None:
            return None
        if mapping_id not in self._owner_mappings:
            owner = visible_mapping(self._session, mapping_id, tenant_id=self._tenant_id)
            self._owner_mappings[mapping_id] = (
                owner if owner is not None and owner.project_id == self._project_id else None
            )
        return self._owner_mappings[mapping_id]

    def taken_over(
        self,
        mapping_id: uuid.UUID | None,
        decide: Callable[[TabularOntologyMapping | None], bool],
    ) -> bool:
        """Whether this run refreshes the records ``mapping_id`` made, decided once per run."""
        if mapping_id is None:
            return False
        if mapping_id not in self._taken_over:
            self._taken_over[mapping_id] = decide(self.owner_mapping(mapping_id))
        return self._taken_over[mapping_id]

    def resolution_merged(self, entity_id: uuid.UUID) -> bool:
        """True when an active graph revision folded this entity into another.

        Its archive belongs to the resolution read model, so a rerun refreshes
        its properties but must not revive it.
        """

        return entity_id in self._merged_member_ids

    def _note_resolution_merged(self, entities: Iterable[tuple[uuid.UUID, Entity]]) -> None:
        """Remember which archived entities an active revision merged away.

        Takes ``(original id, entity)`` pairs. A branch working copy carries a
        new id while the revision names the Main id it was copied from, so a
        copy counts as merged when either id does; checking the copy's id
        alone revived every merged-away member a branch run refreshed.
        """

        # One query per loaded window, and only over the archived entities in
        # it; a live entity has nothing to keep archived.
        archived = [
            (original_id, entity.id)
            for original_id, entity in entities
            if entity.archived_at is not None
        ]
        if not archived:
            return
        merged_ids = resolution_merged_member_ids(
            self._session,
            project_ids=(self._project_id,),
            entity_ids={entity_id for pair in archived for entity_id in pair},
        )
        for original_id, entity_id in archived:
            if original_id not in merged_ids and entity_id not in merged_ids:
                continue
            self._merged_member_ids.update((original_id, entity_id))
            if original_id in self._window_ids:
                self._window_merged_member_ids.update((original_id, entity_id))

    def get_or_load(self, entity_id: uuid.UUID | None) -> Entity | None:
        if entity_id is None:
            return None
        entity = self.get(entity_id)
        if entity is None:
            self.prefetch((entity_id,))
            entity = self.get(entity_id)
        return entity

    def prefetch(self, entity_ids: Iterable[uuid.UUID]) -> None:
        missing = {entity_id for entity_id in entity_ids if entity_id not in self}
        if not missing:
            return
        ordered = list(missing)
        branch_id = current_project_branch_id()
        for offset in range(0, len(ordered), _LOAD_BATCH_SIZE):
            chunk = ordered[offset : offset + _LOAD_BATCH_SIZE]
            # Inside a checked-out branch the writers must receive the branch
            # WORKING COPY (mutating Main's row trips the branch write guard
            # mid-run), while the cache stays keyed by the ORIGINAL id because
            # contributions were written against Main - the same invariant as
            # the full-preload path's _branch_entity_working_copies, applied
            # per window so a large branch run no longer has to hydrate and
            # copy every prior entity up front (a large run could exhaust the
            # worker's memory doing exactly that).
            #
            # An original already REPLACED in this branch cannot be re-loaded
            # by its own id: the ambient branch scope hides the replaced Main
            # row and the working copy carries a different id. Resolve those
            # through the branch-change ledger FIRST - a released window's
            # entity would otherwise silently vanish on re-prefetch, and a
            # miss creates a second entity for a row that already has one.
            if branch_id is not None:
                working_id_by_original: dict[uuid.UUID, uuid.UUID] = {
                    logical_resource_id: resource_id
                    for logical_resource_id, resource_id in self._session.execute(
                        select(
                            col(ProjectBranchChange.logical_resource_id),
                            col(ProjectBranchChange.resource_id),
                        )
                        .where(col(ProjectBranchChange.branch_id) == branch_id)
                        .where(col(ProjectBranchChange.resource_kind) == "entity")
                        .where(col(ProjectBranchChange.logical_resource_id).in_(chunk))
                        .execution_options(include_all_project_branches=True)
                    ).all()
                }
                if working_id_by_original:
                    working_stmt = (
                        select(Entity)
                        .where(col(Entity.project_id) == self._project_id)
                        .where(col(Entity.id).in_(set(working_id_by_original.values())))
                    )
                    working_stmt = _tenant_filter(working_stmt, Entity, self._tenant_id)
                    working_by_id = {
                        entity.id: entity for entity in self._session.scalars(working_stmt).all()
                    }
                    for original_id, working_id in working_id_by_original.items():
                        working = working_by_id.get(working_id)
                        if working is None:
                            continue
                        self[original_id] = working
                        if self._release_windows:
                            self._window_ids.add(original_id)
                    self._note_resolution_merged(
                        (original_id, working_by_id[working_id])
                        for original_id, working_id in working_id_by_original.items()
                        if working_id in working_by_id
                    )
                chunk = [entity_id for entity_id in chunk if entity_id not in self]
                if not chunk:
                    continue
            stmt = (
                select(Entity)
                .where(col(Entity.project_id) == self._project_id)
                .where(col(Entity.id).in_(chunk))
            )
            stmt = _tenant_filter(stmt, Entity, self._tenant_id)
            loaded: list[tuple[uuid.UUID, Entity]] = []
            for entity in self._session.scalars(stmt).all():
                original_id = entity.id
                if branch_id is not None:
                    entity = ensure_branch_entity(self._session, entity, allow_archived=True)
                self[original_id] = entity
                loaded.append((original_id, entity))
                if self._release_windows:
                    self._window_ids.add(original_id)
            self._note_resolution_merged(loaded)

    def pin(self, entity: Entity) -> None:
        """Retain a run-created unresolved endpoint across source batches."""

        self[entity.id] = entity
        self._pinned_ids.add(entity.id)
        if entity.id in self._merged_member_ids:
            self._pinned_merged_member_ids.add(entity.id)
        self._window_ids.discard(entity.id)

    def release_window(self) -> None:
        if not self._release_windows or not self._window_ids:
            return
        # Row draining flushes all entity mutations before this point. Keep the
        # invariant explicit so detaching can never discard an update if a new
        # write path is added without joining the batch contract.
        if self._session.new or self._session.dirty or self._session.deleted:
            self._session.flush()
        for entity_id in self._window_ids - self._pinned_ids:
            entity = self.pop(entity_id, None)
            if entity is not None and object_session(entity) is self._session:
                self._session.expunge(entity)
        self._merged_member_ids.difference_update(
            self._window_merged_member_ids - self._pinned_merged_member_ids
        )
        self._window_merged_member_ids.clear()
        self._window_ids.clear()

    @property
    def cached_count(self) -> int:
        return len(self)


__all__ = ["ExistingEntityCache"]
