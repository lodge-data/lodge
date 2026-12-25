"""One materialization's view of which merged records its cleanup must keep.

See ``identity_resolution.revisions.survivor_sources`` for the rule. This binds
it to a run: the mapping being reconciled, and which of its rows the source
still holds. Contributions of vanished rows are deleted at the end of cleanup,
so until then a stored contribution alone does not prove its row is present.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Iterator, Sequence

from sqlalchemy import update
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import current_project_branch_id
from backend.core.ontology.branch_visibility import main_owned_clause
from backend.models.base import utcnow
from backend.models.knowledge.entities import ARCHIVE_REASON_SOURCE_REMOVED, Entity
from backend.models.tables.tabular_ontology import (
    EntityTabularContribution,
    TabularOntologyMapping,
)
from backend.modules.ontology.foreign_inbound import lift_foreign_link_tombstones
from backend.modules.ontology.identity_resolution.revisions.survivor_sources import (
    RemovedSource,
    removed_survivors_of,
    survivors_left_without_sources,
    survivors_with_sources,
)
from backend.modules.ontology.operations.object_state import ensure_branch_entity
from backend.modules.ontology.property_values.service import sync_property_values_for_entity_ids
from backend.modules.ontology.tabular_mapping.materialization.affected_scope import AffectedRowScope
from backend.modules.ontology.tabular_mapping.materialization.input_writes import (
    materialization_input_write,
)
from backend.modules.ontology.tabular_mapping.materialization.state import MaterializedRows
from backend.modules.project_branches.copy_on_write_bulk import visible_rows_for_kind

_WINDOW = 5_000


class MergedMemberSources:
    """Keeps, retires and restores survivors by the sources of their whole group."""

    def __init__(
        self,
        session: Session,
        *,
        mapping: TabularOntologyMapping,
        row_result: MaterializedRows | None = None,
        affected_scope: AffectedRowScope | None = None,
    ) -> None:
        self._session = session
        self._mapping = mapping
        self._row_result = row_result
        self._affected_scope = affected_scope

    def kept(
        self,
        entity_ids: Sequence[uuid.UUID],
        *,
        replaced_datatable_ids: Sequence[uuid.UUID] = (),
    ) -> set[uuid.UUID]:
        """Of these, the survivors a merged member still supports."""
        return survivors_with_sources(
            self._session,
            project_id=self._mapping.project_id,
            entity_ids=entity_ids,
            removed=self._removed(replaced_datatable_ids),
        )

    def left_without_sources(self, member_ids: Sequence[uuid.UUID]) -> list[uuid.UUID]:
        """Survivors whose last source was a vanished row of one of these members."""
        return survivors_left_without_sources(
            self._session,
            project_id=self._mapping.project_id,
            member_ids=member_ids,
            removed=self._removed(()),
        )

    def left_by_replaced(
        self,
        predecessor_mapping_ids: Sequence[uuid.UUID],
        *,
        replaced_datatable_ids: Sequence[uuid.UUID],
    ) -> Iterator[list[uuid.UUID]]:
        """Survivors whose last source was a row only a replaced mapping listed.

        Read before the replaced mappings' evidence is deleted, which is also
        what leaves later runs nothing to read here.
        """
        after = uuid.UUID(int=0)
        entity_id = col(EntityTabularContribution.entity_id)
        while True:
            produced = list(
                self._session.scalars(
                    select(entity_id)
                    .where(
                        col(EntityTabularContribution.project_id) == self._mapping.project_id,
                        col(EntityTabularContribution.mapping_id).in_(predecessor_mapping_ids),
                        entity_id > after,
                    )
                    .distinct()
                    .order_by(entity_id)
                    .limit(_WINDOW)
                )
            )
            if not produced:
                return
            after = produced[-1]
            left = survivors_left_without_sources(
                self._session,
                project_id=self._mapping.project_id,
                member_ids=produced,
                removed=self._removed(replaced_datatable_ids, predecessor_mapping_ids),
            )
            if left:
                yield left

    def restore_removed(self) -> int:
        """Bring back survivors an earlier cleanup archived while this run lists a member."""
        restored = 0
        if self._row_result is None:
            return restored
        for window in self._row_result.entity_id_windows(_WINDOW, distinct=True):
            survivors = removed_survivors_of(
                self._session, project_id=self._mapping.project_id, member_ids=window
            )
            if survivors:
                restored += self._restore(survivors)
        return restored

    def _restore(self, survivors: list[uuid.UUID]) -> int:
        if current_project_branch_id() is None:
            with materialization_input_write(self._session, "entity", survivors):
                restored = list(
                    self._session.scalars(
                        update(Entity)
                        .where(
                            col(Entity.id).in_(survivors),
                            col(Entity.archived_at).is_not(None),
                            col(Entity.archived_reason) == ARCHIVE_REASON_SOURCE_REMOVED,
                            main_owned_clause(Entity),
                        )
                        .values(archived_at=None, updated_at=utcnow())
                        .returning(col(Entity.id))
                    )
                )
        else:
            visible = visible_rows_for_kind(
                self._session, Entity, survivors, resource_kind="entity"
            )
            restored = []
            for entity in visible.values():
                if entity.archived_reason != ARCHIVE_REASON_SOURCE_REMOVED:
                    continue
                working = ensure_branch_entity(self._session, entity, allow_archived=True)
                working.archived_at = None
                working.archived_reason = None
                self._session.add(working)
                restored.append(working.id)
            self._session.flush()
        lift_foreign_link_tombstones(self._session, restored)
        # The archive dropped the record's map placement; this rebuilds it with
        # the typed values.
        sync_property_values_for_entity_ids(
            self._session,
            tenant_id=self._mapping.tenant_id,
            project_id=self._mapping.project_id,
            entity_ids=restored,
        )
        return len(restored)

    def _removed(
        self,
        replaced_datatable_ids: Sequence[uuid.UUID],
        predecessor_mapping_ids: Sequence[uuid.UUID] = (),
    ) -> RemovedSource:
        return RemovedSource(
            mapping_ids=(self._mapping.id, *predecessor_mapping_ids),
            datatable_ids=(self._mapping.datatable_id, *replaced_datatable_ids),
            present_row_keys=self._present_row_keys,
        )

    def _present_row_keys(self, row_keys: Iterable[str]) -> set[str]:
        keys = set(row_keys)
        if self._row_result is None:
            return keys
        # An incremental run read only the rows it names; every other stored
        # row is still in the source.
        checked = (
            keys
            if self._affected_scope is None
            else set(self._session.scalars(self._affected_keys(keys)))
        )
        scratch = self._row_result.scratch
        if scratch is None:
            missing = checked - self._row_result.seen_entity_keys
        else:
            missing = {
                key
                for window in scratch.missing_entity_key_windows(sorted(checked))
                for key in window
            }
        return keys - missing

    def _affected_keys(self, keys: set[str]):
        assert self._affected_scope is not None
        scoped = self._affected_scope.keys().subquery()
        return select(scoped.c.key).where(scoped.c.key.in_(sorted(keys)))


__all__ = ["MergedMemberSources"]
