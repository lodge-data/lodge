"""Bounded ORM cache for relationships reused by tabular materialization."""

from __future__ import annotations

import uuid
from collections.abc import Iterable

from sqlalchemy import ARRAY, String, and_, cast, func
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import object_session
from sqlmodel import Session, col, select

from backend.models.knowledge.entities import EntityRelationship
from backend.modules.ontology.tabular_mapping.common import _tenant_filter
from backend.modules.ontology.tabular_mapping.materialization.relationship_buffers import (
    TabularRelationshipRef,
)

RelationshipKey = tuple[uuid.UUID, uuid.UUID, str]
_LOAD_BATCH_SIZE = 5_000


class ExistingRelationshipCache(dict[RelationshipKey, TabularRelationshipRef]):
    """Retain only the relationship ORM rows needed by the current write window."""

    def __init__(
        self,
        session: Session,
        *,
        project_id: uuid.UUID,
        tenant_id: uuid.UUID | None,
        initial: dict[RelationshipKey, TabularRelationshipRef] | None = None,
        release_windows: bool,
    ) -> None:
        self._session = session
        self._project_id = project_id
        self._tenant_id = tenant_id
        self._release_windows = release_windows
        self._known_absent: set[RelationshipKey] = set()
        super().__init__(initial or {})

    def prefetch(self, relationship_keys: Iterable[RelationshipKey]) -> None:
        missing = {
            key for key in relationship_keys if key not in self and key not in self._known_absent
        }
        if not missing:
            return
        ordered = list(missing)
        loaded: set[RelationshipKey] = set()
        for offset in range(0, len(ordered), _LOAD_BATCH_SIZE):
            chunk = ordered[offset : offset + _LOAD_BATCH_SIZE]
            # The keys as a joined relation, one endpoint-index probe each: a
            # row-value IN list of thousands of keys is one OR the planner
            # tests against every relationship of the project.
            keys = (
                func.unnest(
                    cast([key[0] for key in chunk], ARRAY(PG_UUID(as_uuid=True))),
                    cast([key[1] for key in chunk], ARRAY(PG_UUID(as_uuid=True))),
                    cast([key[2] for key in chunk], ARRAY(String)),
                )
                .table_valued("from_entity_id", "to_entity_id", "relationship_type")
                .render_derived(name="window_key")
            )
            stmt = (
                select(EntityRelationship)
                .join(
                    keys,
                    and_(
                        col(EntityRelationship.from_entity_id) == keys.c.from_entity_id,
                        col(EntityRelationship.to_entity_id) == keys.c.to_entity_id,
                        col(EntityRelationship.relationship_type) == keys.c.relationship_type,
                    ),
                )
                .where(col(EntityRelationship.project_id) == self._project_id)
            )
            stmt = _tenant_filter(stmt, EntityRelationship, self._tenant_id)
            for relationship in self._session.scalars(stmt).all():
                key = (
                    relationship.from_entity_id,
                    relationship.to_entity_id,
                    relationship.relationship_type,
                )
                self[key] = relationship
                loaded.add(key)
        self._known_absent.update(missing - loaded)

    def known_absent(self, key: RelationshipKey) -> bool:
        return key in self._known_absent

    def release_window(self) -> None:
        if not self._release_windows:
            return
        if self._session.new or self._session.dirty or self._session.deleted:
            self._session.flush()
        for relationship in tuple(self.values()):
            if (
                isinstance(relationship, EntityRelationship)
                and object_session(relationship) is self._session
            ):
                self._session.expunge(relationship)
        self.clear()
        self._known_absent.clear()

    def release_keys(self, relationship_keys: Iterable[RelationshipKey]) -> None:
        if not self._release_windows:
            return
        for key in relationship_keys:
            relationship = self.pop(key, None)
            self._known_absent.discard(key)
            if (
                isinstance(relationship, EntityRelationship)
                and object_session(relationship) is self._session
            ):
                self._session.expunge(relationship)

    @property
    def releases_windows(self) -> bool:
        return self._release_windows


__all__ = ["ExistingRelationshipCache", "RelationshipKey"]
