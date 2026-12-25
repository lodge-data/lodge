"""Bounded relationship windows for entity detail read models."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.modules.assets.types import AssetKind
from backend.modules.ontology.read_models.relationship_hydration import (
    relationship_evidence_by_id,
    relationship_summaries_by_id,
    relationships_by_id,
)
from backend.modules.ontology.read_models.revision import canonical_relationship_window_for_entity
from backend.modules.ontology.read_models.revision_entity_relationship_windows import (
    canonical_relationship_windows_for_entities,
)
from backend.modules.ontology.read_models.revision_sql import CanonicalRelationshipRow
from backend.modules.ontology.read_models.service import (
    _endpoint_context_from_entities,
    _entities_by_id,
    _serialize_relationship,
)
from backend.modules.ontology.record_rendering import (
    relationship_fields,
    render_relationships,
)
from backend.modules.permissions.data_access.record_admission import (
    operation_denials,
    required_operations,
)
from backend.modules.permissions.data_access.rules import AccessOperation

DEFAULT_ENTITY_RELATIONSHIP_LIMIT = 250


@dataclass(frozen=True)
class RelationshipReadModelWindow:
    rows: list[dict[str, Any]]
    limit: int
    has_more: bool
    total: int

    @property
    def returned(self) -> int:
        return len(self.rows)

    def meta(self) -> dict[str, Any]:
        return {
            "limit": self.limit,
            "returned": self.returned,
            "has_more": self.has_more,
            "total": self.total,
        }


def relationship_read_model_window_for_entity(
    session: Session,
    entity_id: uuid.UUID,
    *,
    operation: AccessOperation = "read",
    limit: int = DEFAULT_ENTITY_RELATIONSHIP_LIMIT,
    offset: int = 0,
    as_of: datetime | None = None,
    valid_from: datetime | None = None,
    valid_to: datetime | None = None,
    relationship_type: str | None = None,
) -> RelationshipReadModelWindow:
    """Return a bounded canonical relationship window for entity detail surfaces.

    The canonical statement applies row-level security and ``operation``'s
    requirements to every edge and both endpoints before ``LIMIT``, so the rows,
    ``total`` and ``has_more`` agree.
    """

    normalized_limit = max(1, limit)
    canonical_entity_id, canonical_rows, total = canonical_relationship_window_for_entity(
        session,
        entity_id,
        operation=operation,
        limit=normalized_limit + 1,
        offset=offset,
        as_of=as_of,
        valid_from=valid_from,
        valid_to=valid_to,
        relationship_type=relationship_type,
    )
    has_more = len(canonical_rows) > normalized_limit
    canonical_rows = canonical_rows[:normalized_limit]
    if not canonical_rows:
        return RelationshipReadModelWindow(
            rows=[], limit=normalized_limit, has_more=False, total=total
        )
    # The canonical window already resolved this entity, so the identity map
    # answers this without another statement.
    entity = session.get(Entity, entity_id)
    if entity is None:
        return RelationshipReadModelWindow(
            rows=[], limit=normalized_limit, has_more=False, total=total
        )
    serializer = CanonicalRowSerializer(
        session,
        canonical_rows,
        project_id=entity.project_id,
        tenant_id=entity.tenant_id,
        operation=operation,
    )
    return RelationshipReadModelWindow(
        rows=[
            payload
            for row in canonical_rows
            if (payload := serializer.serialize(row, canonical_entity_id)) is not None
        ],
        limit=normalized_limit,
        has_more=has_more,
        total=total,
    )


class CanonicalRowSerializer:
    """Renders canonical relationship rows with everything loaded once for all of them.

    Relationship rows, their readable protected values and operation refusals,
    endpoint entities and evidence are each loaded for the whole set in one
    query apiece, then every row is serialized the same way. A row that appears
    in several windows is serialized once per window, because each window
    orients the far-endpoint projection toward its own entity.
    """

    def __init__(
        self,
        session: Session,
        rows: Sequence[CanonicalRelationshipRow],
        *,
        project_id: uuid.UUID,
        tenant_id: uuid.UUID | None,
        operation: AccessOperation = "read",
        view: Literal["full", "summary"] = "full",
    ) -> None:
        self._view = view
        relationship_ids = list(dict.fromkeys(row.relationship_id for row in rows))
        self._relationships = (
            relationship_summaries_by_id(
                session, relationship_ids, project_id=project_id, tenant_id=tenant_id
            )
            if view == "summary"
            else relationships_by_id(
                session, relationship_ids, project_id=project_id, tenant_id=tenant_id
            )
        )
        ordered = [
            self._relationships[relationship_id]
            for relationship_id in relationship_ids
            if relationship_id in self._relationships
        ]
        # Summary rows omit properties, so skip querying entity_restricted_properties
        # when no non-read operation checks are required. When an operation (such as
        # public ``embed``) must still be enforced, drop whole-record refusals.
        self._rendered: dict[uuid.UUID, dict[str, Any]]
        if view == "summary":
            if required_operations(operation):
                denied = operation_denials(
                    session,
                    project_id,
                    AssetKind.RELATIONSHIP,
                    [rel.id for rel in ordered],
                    operation,
                )
                self._rendered = {
                    rel.id: relationship_fields(rel)
                    for rel in ordered
                    if "" not in denied.get(rel.id, ())
                }
            else:
                self._rendered = {rel.id: relationship_fields(rel) for rel in ordered}
        else:
            # Readable protected values and the operation's refusals, once for the set.
            self._rendered = {
                uuid.UUID(str(rendered["id"])): rendered
                for rendered in render_relationships(
                    session, project_id, ordered, operation=operation
                )
            }
        self._endpoint_entities = _entities_by_id(
            session,
            {
                endpoint_id
                for row in rows
                for endpoint_id in (row.canonical_from_entity_id, row.canonical_to_entity_id)
            },
            operation=operation,
            project_id=project_id,
            tenant_id=tenant_id,
            compact=view == "summary",
        )
        self._evidence: dict[uuid.UUID, list[Any]] = (
            {} if view == "summary" else relationship_evidence_by_id(session, ordered)
        )

    def serialize(
        self, row: CanonicalRelationshipRow, current_canonical_entity_id: uuid.UUID | None
    ) -> dict[str, Any] | None:
        """The row as the window serves it, or ``None`` when gone or refused."""

        relationship = self._relationships.get(row.relationship_id)
        rendered = self._rendered.get(row.relationship_id)
        if relationship is None or rendered is None:
            return None
        endpoint_context = _endpoint_context_from_entities(
            relationship,
            canonical_row=row,
            source=self._endpoint_entities.get(row.canonical_from_entity_id),
            target=self._endpoint_entities.get(row.canonical_to_entity_id),
            current_canonical_entity_id=current_canonical_entity_id,
        )
        if self._view == "summary":
            return {
                "id": str(relationship.id),
                "relationship_type": rendered.get("relationship_type"),
                "valid_from": rendered.get("valid_from"),
                "valid_to": rendered.get("valid_to"),
                **endpoint_context,
            }
        return _serialize_relationship(
            relationship,
            rendered=rendered,
            endpoint_context=endpoint_context,
            evidence_rows=self._evidence.get(relationship.id, []),
            proposal_rows=[],
        )


def relationship_read_model_windows_for_entities(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    entity_ids: list[uuid.UUID],
    limit_per_entity: int,
    operation: AccessOperation = "read",
    as_of: datetime | None = None,
    valid_from: datetime | None = None,
    valid_to: datetime | None = None,
    relationship_type: str | None = None,
    view: Literal["full", "summary"] = "full",
) -> dict[uuid.UUID, RelationshipReadModelWindow]:
    """The first window of every requested entity from one canonical query.

    Relationship rows, protected values, endpoint entities and evidence are each
    loaded once for the whole batch, then serialized per entity exactly as
    the single-entity window is.
    """

    limit = max(1, limit_per_entity)
    canonical = canonical_relationship_windows_for_entities(
        session,
        project_id=project_id,
        tenant_id=tenant_id,
        entity_ids=entity_ids,
        limit_per_entity=limit,
        operation=operation,
        as_of=as_of,
        valid_from=valid_from,
        valid_to=valid_to,
        relationship_type=relationship_type,
    )
    serializer = CanonicalRowSerializer(
        session,
        [row for window in canonical.values() for row in window.rows],
        project_id=project_id,
        tenant_id=tenant_id,
        operation=operation,
        view=view,
    )
    windows: dict[uuid.UUID, RelationshipReadModelWindow] = {}
    for entity_id, window in canonical.items():
        serialized = [
            payload
            for row in window.rows
            if (payload := serializer.serialize(row, window.canonical_entity_id)) is not None
        ]
        windows[entity_id] = RelationshipReadModelWindow(
            rows=serialized, limit=limit, has_more=window.total > limit, total=window.total
        )
    return windows


def relationship_read_model_type_windows(
    session: Session,
    entity: Entity,
    *,
    limit_per_type: int,
    type_limits: dict[str, int],
    operation: AccessOperation = "read",
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Every relationship kind in one governed, independently bounded window."""
    return relationship_read_model_type_windows_for_entities(
        session,
        project_id=entity.project_id,
        tenant_id=entity.tenant_id,
        entity_ids=[entity.id],
        limit_per_type=limit_per_type,
        type_limits=type_limits,
        operation=operation,
    ).get(entity.id, ([], {}))


def relationship_read_model_type_windows_for_entities(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    entity_ids: list[uuid.UUID],
    limit_per_type: int,
    type_limits: dict[str, int],
    operation: AccessOperation = "read",
) -> dict[uuid.UUID, tuple[list[dict[str, Any]], dict[str, int]]]:
    """Share canonical resolution and hydration across independently capped windows.

    Totals cover every visible relationship; a busy kind or entity cannot
    crowd another out of its preview. The same serializer screens each row.
    """
    windows = canonical_relationship_windows_for_entities(
        session,
        project_id=project_id,
        tenant_id=tenant_id,
        entity_ids=entity_ids,
        limit_per_entity=max(1, limit_per_type),
        operation=operation,
        group_by_relationship_type=True,
        type_limits=type_limits,
    )
    serializer = CanonicalRowSerializer(
        session,
        [row for window in windows.values() for row in window.rows],
        project_id=project_id,
        tenant_id=tenant_id,
        operation=operation,
        view="summary",
    )
    return {
        entity_id: (
            [
                payload
                for row in window.rows
                if (payload := serializer.serialize(row, window.canonical_entity_id)) is not None
            ],
            window.type_totals,
        )
        for entity_id, window in windows.items()
    }


__all__ = [
    "DEFAULT_ENTITY_RELATIONSHIP_LIMIT",
    "CanonicalRowSerializer",
    "RelationshipReadModelWindow",
    "relationship_read_model_window_for_entity",
    "relationship_read_model_windows_for_entities",
]
