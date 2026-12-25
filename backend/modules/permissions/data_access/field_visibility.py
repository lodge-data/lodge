"""Which protected fields a reader may see, decided the way the database decides.

A field is protected on a record when a rule (or another source) contributes a
requirement for that one property. Row security hides the field's values from a
reader unless every tuple contributed for it is in the reader's visible set
(``lodge_property_hidden_fields`` in migration 0959). The admin explanations and
the persona comparison read the same contributions here, so what they report
cannot disagree with what a reader actually gets.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass

from sqlalchemy import text
from sqlmodel import Session

from backend.modules.permissions.access_changes.model import requirement_from_tuple
from backend.modules.permissions.data_access.tuples import (
    AccessRequirements,
    PrincipalGrants,
    combine_requirements,
)


@dataclass(frozen=True)
class ProtectedField:
    """One protected property on one record, with everything a reader must hold."""

    name: str
    tuple_ids: frozenset[uuid.UUID]
    requirement: AccessRequirements
    sources: frozenset[tuple[str, uuid.UUID]]

    def readable_with(self, grants: PrincipalGrants) -> bool:
        """Whether a reader holding ``grants`` would see this field's values."""
        return grants.permits(self.requirement)

    def readable_through(self, visible_tuples: set[uuid.UUID]) -> bool:
        """Whether a reader whose enforced visible set is ``visible_tuples`` sees it."""
        return self.tuple_ids <= visible_tuples


def protected_fields(
    session: Session, project_id: uuid.UUID, asset_kind: str, record_ids: Iterable[str]
) -> dict[str, list[ProtectedField]]:
    """Every protected field of the given records, keyed by record id, sorted by name."""
    ids = list(record_ids)
    if not ids:
        return {}
    rows = session.execute(
        text(
            "SELECT coalesce(i.asset_id, s.target_id)::text, s.property_name, s.source_kind, "
            "s.source_id, s.tuple_id, t.scope_requirements, t.markings "
            "FROM lodge_private.access_field_sources s "
            "LEFT JOIN lodge_private.asset_access_instances i ON i.project_id = s.project_id "
            "AND i.asset_kind = s.target_kind AND i.logical_asset_id = s.target_id "
            "JOIN access_tuples t ON t.id = s.tuple_id "
            "WHERE s.project_id = :project AND s.target_kind = :kind "
            "AND coalesce(i.asset_id, s.target_id) = ANY(CAST(:ids AS uuid[]))"
        ),
        {"project": project_id, "kind": asset_kind, "ids": ids},
    ).all()
    tuples: dict[tuple[str, str], set[uuid.UUID]] = defaultdict(set)
    requirements: dict[tuple[str, str], list[AccessRequirements]] = defaultdict(list)
    sources: dict[tuple[str, str], set[tuple[str, uuid.UUID]]] = defaultdict(set)
    for record_id, name, source_kind, source_id, tuple_id, scopes, markings in rows:
        key = (record_id, name)
        if tuple_id not in tuples[key]:
            requirements[key].append(requirement_from_tuple(scopes or [], list(markings or [])))
        tuples[key].add(tuple_id)
        sources[key].add((source_kind, source_id))
    by_record: dict[str, list[ProtectedField]] = defaultdict(list)
    for (record_id, name), tuple_ids in sorted(tuples.items()):
        by_record[record_id].append(
            ProtectedField(
                name=name,
                tuple_ids=frozenset(tuple_ids),
                requirement=combine_requirements(requirements[(record_id, name)]),
                sources=frozenset(sources[(record_id, name)]),
            )
        )
    return dict(by_record)


def visible_tuples(
    session: Session,
    project_id: uuid.UUID,
    principal_kind: str,
    principal_id: str,
    tuple_ids: Iterable[uuid.UUID],
) -> set[uuid.UUID]:
    """Which of ``tuple_ids`` are in the principal's enforced visible set."""
    wanted = [str(value) for value in tuple_ids]
    if not wanted:
        return set()
    return set(
        session.execute(
            text(
                "SELECT tuple_id FROM principal_visible_tuples WHERE project_id = :project "
                "AND principal_kind = :kind AND principal_id = :id "
                "AND tuple_id = ANY(CAST(:tuples AS uuid[]))"
            ),
            {"project": project_id, "kind": principal_kind, "id": principal_id, "tuples": wanted},
        ).scalars()
    )


__all__ = ["ProtectedField", "protected_fields", "visible_tuples"]
