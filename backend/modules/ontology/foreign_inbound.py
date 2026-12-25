"""Links that point into a project from other projects of its tenant.

Writes stay home (rule 5): deleting, moving or re-typing something in project
A never edits the links that project B holds into it. Instead A learns about
them first. The counts come from definer functions, so they do not shrink to
the projects the caller can read; a person who cannot read B must still be
stopped from removing what B links to.

* an entity with inbound links is never hard-deleted. Removing it archives the
  row and writes a tombstone that says why, so every link keeps resolving to
  "deleted record, with its reason";
* a project with inbound links, or that other projects' relationship types or
  active tabular mappings name, cannot be deleted or moved to another tenant
  until they are removed, and the refusal names each linking project with its
  counts (a project the caller cannot read is named "Restricted projects");
* an entity type that other projects link to or map onto cannot be deprecated
  or deleted until the dependents are listed and the caller acknowledges them.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from sqlalchemy import bindparam, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlmodel import Session

from backend.core.ontology.branch_visibility import main_owned_sql
from backend.models.projects.projects import Project

if TYPE_CHECKING:
    from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition

RETIRED_REASON = "deleted_with_foreign_links"
#: Why a system archive ended a record that other projects link to.
SOURCE_ROW_REMOVED_REASON = "source_row_removed"
SOURCE_DOCUMENT_REMOVED_REASON = "source_document_removed"
GEOFENCE_ARCHIVED_REASON = "geofence_archived"
#: Tombstones of rows that still exist, archived. Restoring the row lifts them.
ARCHIVE_REASONS = (
    RETIRED_REASON,
    SOURCE_ROW_REMOVED_REASON,
    SOURCE_DOCUMENT_REMOVED_REASON,
    GEOFENCE_ARCHIVED_REASON,
)


@dataclass(frozen=True)
class InboundLinks:
    """What a project holds that depends on the project asked about.

    ``links`` counts its relationships into that project. For a whole project,
    ``relationship_types`` counts its relationship type sides that name it and
    ``mappings`` its active tabular mappings whose targets are there.
    """

    project_id: uuid.UUID | None
    project_name: str
    links: int
    relationship_types: int = 0
    mappings: int = 0

    def describe(self) -> str:
        counts = [
            (self.links, "link", "links"),
            (self.relationship_types, "relationship type", "relationship types"),
            (self.mappings, "mapping", "mappings"),
        ]
        named = [f"{count:,} {one if count == 1 else many}" for count, one, many in counts if count]
        return f"{self.project_name} ({', '.join(named) or '0 links'})"


@dataclass(frozen=True)
class TypeDependent:
    """A relationship type or tabular mapping of another project that uses an entity type."""

    kind: str
    project_id: uuid.UUID | None
    project_name: str
    object_id: uuid.UUID | None
    name: str

    def to_payload(self) -> dict[str, str | None]:
        """The dependent as the API lists it."""

        return {
            "kind": self.kind,
            "project_id": str(self.project_id) if self.project_id else None,
            "project_name": self.project_name,
            "id": str(self.object_id) if self.object_id else None,
            "name": self.name,
        }


class ForeignLinksError(ValueError):
    """The change would leave another project's links pointing at something that is gone."""

    def __init__(self, message: str, *, links: list[InboundLinks]) -> None:
        super().__init__(message)
        self.links = links


class TypeDependentsError(ValueError):
    """The type is used by other projects, and the caller has not acknowledged them."""

    def __init__(self, message: str, *, dependents: list[TypeDependent]) -> None:
        super().__init__(message)
        self.dependents = dependents


def _display_name(names: dict[uuid.UUID, str], project_id: uuid.UUID | None) -> str:
    """A project's name, or a label that does not reveal a project the caller cannot read.

    A known id the caller cannot read is "Restricted project". A row without an
    id stands for projects the definer function would not name.
    """

    if project_id is None:
        return "Restricted projects"
    return names.get(project_id, "Restricted project")


def _names(session: Session, project_ids: Iterable[uuid.UUID | None]) -> dict[uuid.UUID, str]:
    ids = list(dict.fromkeys(project_id for project_id in project_ids if project_id is not None))
    if not ids:
        return {}
    rows = session.execute(
        text("SELECT id, name FROM projects WHERE id = ANY(CAST(:ids AS uuid[]))"),
        {"ids": ids},
    ).all()
    return {row[0]: row[1] for row in rows}


def inbound_links_by_project(session: Session, owner_project_id: uuid.UUID) -> list[InboundLinks]:
    """Every project that links into ``owner_project_id`` or names it, with its counts."""

    rows = session.execute(
        text(
            "SELECT linking_project_id, links, relationship_types, mappings "
            "FROM lodge_inbound_link_projects(:owner)"
        ),
        {"owner": owner_project_id},
    ).all()
    names = _names(session, (row[0] for row in rows))
    return sorted(
        (
            InboundLinks(
                project_id=row[0],
                project_name=_display_name(names, row[0]),
                links=int(row[1]),
                relationship_types=int(row[2]),
                mappings=int(row[3]),
            )
            for row in rows
        ),
        key=lambda item: (item.project_name.lower(), str(item.project_id)),
    )


def describe_inbound_links(links: list[InboundLinks]) -> str:
    return ", ".join(item.describe() for item in links)


def require_no_inbound_links(session: Session, project: Project, *, action: str) -> None:
    """Refuse ``action`` on a project while other projects link to it or name it."""

    links = inbound_links_by_project(session, project.id)
    if links:
        raise ForeignLinksError(
            f"This project cannot be {action} while other projects link to its records or "
            "name it in relationship types or mappings. Remove those first: "
            f"{describe_inbound_links(links)}.",
            links=links,
        )


def require_no_cross_project_links(session: Session, project: Project) -> None:
    """Refuse to move ``project`` to another tenant while it is linked to or from other projects.

    Another tenant's records cannot be linked (rule 8). Inbound links belong to
    other projects and are listed by linking project; the project's own links
    out, and the relationship types that name other projects, would become
    cross-tenant the moment it moved.
    """

    require_no_inbound_links(session, project, action="moved to another organization")
    outbound = session.execute(
        text(
            "SELECT owner_project, count(*) FROM ("
            "SELECT from_entity_project_id AS owner_project FROM entity_relationships "
            "WHERE project_id = :project AND from_entity_project_id IS NOT NULL "
            "UNION ALL SELECT to_entity_project_id FROM entity_relationships "
            "WHERE project_id = :project AND to_entity_project_id IS NOT NULL) links "
            "GROUP BY owner_project"
        ),
        {"project": project.id},
    ).all()
    declared = session.execute(
        text(
            "SELECT count(*) FROM relationship_type_definitions WHERE project_id = :project "
            "AND (from_type_project_id IS NOT NULL OR to_type_project_id IS NOT NULL)"
        ),
        {"project": project.id},
    ).scalar_one()
    mappings = session.execute(
        text(
            "SELECT count(DISTINCT m.id) FROM tabular_ontology_mappings m "
            "CROSS JOIN LATERAL jsonb_array_elements(CASE WHEN jsonb_typeof("
            "m.mapping_config::jsonb -> 'relationship_mappings') = 'array' "
            "THEN m.mapping_config::jsonb -> 'relationship_mappings' ELSE '[]'::jsonb END) rel "
            "WHERE m.project_id = :project AND m.status = 'active' "
            "AND coalesce(rel ->> 'target_project_id', '') NOT IN ('', CAST(:project AS text))"
        ),
        {"project": project.id},
    ).scalar_one()
    if outbound or declared or mappings:
        names = _names(session, (row[0] for row in outbound))
        targets = [
            InboundLinks(row[0], _display_name(names, row[0]), int(row[1])) for row in outbound
        ]
        raise ForeignLinksError(
            "This project links to records of other projects, which would then belong to "
            "another organization. Remove those links, the relationship types and the "
            "mappings that name other projects first. Links: "
            f"{describe_inbound_links(targets) or 'none'}. Relationship types that name "
            f"another project: {declared:,}. Active mappings that target another project: "
            f"{mappings:,}.",
            links=targets,
        )


_ENTITY_IDS = bindparam("ids", type_=ARRAY(PG_UUID(as_uuid=True)))


def inbound_links_for_entities(
    session: Session, entity_ids: Iterable[uuid.UUID]
) -> dict[uuid.UUID, list[InboundLinks]]:
    """For each entity that other projects link to, the linking projects with their counts."""

    ids = list(dict.fromkeys(entity_ids))
    if not ids:
        return {}
    rows = session.execute(
        text(
            "SELECT entity_id, linking_project_id, links FROM lodge_inbound_link_entities(:ids)"
        ).bindparams(_ENTITY_IDS),
        {"ids": ids},
    ).all()
    names = _names(session, (row[1] for row in rows))
    found: dict[uuid.UUID, list[InboundLinks]] = defaultdict(list)
    for entity_id, project_id, links in rows:
        found[entity_id].append(InboundLinks(project_id, _display_name(names, project_id), links))
    return {
        entity_id: sorted(items, key=lambda i: str(i.project_id))
        for entity_id, items in found.items()
    }


def retire_with_foreign_links(
    session: Session, entity_ids: Iterable[uuid.UUID], *, actor_id: uuid.UUID | None
) -> int:
    """Archive these Main entities and tombstone them; the rows stay (never a hard delete).

    Returns the number of tombstones written. An entity that is already archived
    keeps its archive time. An earlier archive tombstone takes this reason.
    """

    ids = sorted(dict.fromkeys(entity_ids), key=str)
    if not ids:
        return 0
    session.execute(
        text(
            "UPDATE entities e SET archived_at = coalesce(archived_at, now()), updated_at = now() "
            f"WHERE e.id = ANY(:ids) AND {main_owned_sql('e', table='entities')}"
        ).bindparams(_ENTITY_IDS),
        {"ids": ids},
    )
    return _write_archive_tombstones(session, ids, reason=RETIRED_REASON, actor_id=actor_id)


def tombstone_archived_with_inbound_links(
    session: Session,
    project_id: uuid.UUID,
    archived_ids: Iterable[uuid.UUID],
    *,
    reason: str,
    actor_id: uuid.UUID | None = None,
) -> int:
    """Tombstone the just-archived entities of ``project_id`` that other projects link to.

    A system archive (materialization cleanup, a removed source document, an
    archived geofence) calls this once per batch with the ids it archived, so a
    linking project reads "deleted record" and ``reason`` instead of a bare
    archived row (rule 6). One probe answers the whole batch, and a project that
    no other project links into answers it from two index probes. Returns the
    tombstones written.
    """

    if reason not in ARCHIVE_REASONS:
        raise ValueError(f"unknown archive tombstone reason {reason!r}")
    ids = sorted(dict.fromkeys(archived_ids), key=str)
    if not ids:
        return 0
    linked = list(
        session.execute(
            text("SELECT lodge_inbound_linked_entities(:project, :ids)").bindparams(_ENTITY_IDS),
            {"project": project_id, "ids": ids},
        ).scalars()
    )
    if not linked:
        return 0
    return _write_archive_tombstones(session, linked, reason=reason, actor_id=actor_id)


def _write_archive_tombstones(
    session: Session, ids: list[uuid.UUID], *, reason: str, actor_id: uuid.UUID | None
) -> int:
    """Tombstone archived Main rows. An archive tombstone already there takes the new reason.

    A tombstone of a hard-deleted row (a branch merge, discard or purge) is left
    alone, because its row is gone and cannot be archived again.
    """

    result = session.execute(
        text(
            "INSERT INTO entity_tombstones (tenant_id, entity_id, project_id, reason, actor_id, "
            "access_tuple_id, owning_branch_id, created_at) "
            "SELECT e.tenant_id, e.id, e.project_id, :reason, :actor, e.access_tuple_id, "
            "e.project_branch_id, now() FROM entities e "
            "WHERE e.id = ANY(:ids) AND e.archived_at IS NOT NULL "
            f"AND {main_owned_sql('e', table='entities')} "
            "ON CONFLICT (entity_id) DO UPDATE SET reason = EXCLUDED.reason, "
            "actor_id = EXCLUDED.actor_id, access_tuple_id = EXCLUDED.access_tuple_id, "
            "created_at = EXCLUDED.created_at "
            "WHERE entity_tombstones.reason = ANY(:archive_reasons)"
        ).bindparams(_ENTITY_IDS),
        {"ids": ids, "reason": reason, "actor": actor_id, "archive_reasons": list(ARCHIVE_REASONS)},
    )
    return int(result.rowcount or 0)  # type: ignore[attr-defined]


def lift_foreign_link_tombstone(session: Session, entity_id: uuid.UUID) -> None:
    """Restoring an entity takes back the tombstone that its archive wrote."""

    lift_foreign_link_tombstones(session, [entity_id])


def lift_foreign_link_tombstones(session: Session, entity_ids: Iterable[uuid.UUID]) -> None:
    """Reviving these entities takes back the tombstones their archives wrote.

    Only archive tombstones are lifted. A tombstone of a hard-deleted row stays,
    and an id without a tombstone (a branch working copy, whose physical id is
    never tombstoned, or a row that was never archived) changes nothing.
    """

    ids = sorted(dict.fromkeys(entity_ids), key=str)
    if not ids:
        return
    session.execute(
        text(
            "DELETE FROM entity_tombstones WHERE entity_id = ANY(:ids) AND reason = ANY(:reasons)"
        ).bindparams(_ENTITY_IDS),
        {"ids": ids, "reasons": list(ARCHIVE_REASONS)},
    )


def entity_type_dependents(
    session: Session, *, project_id: uuid.UUID, type_name: str
) -> list[TypeDependent]:
    """Relationship types and active mappings of other projects that use this entity type."""

    rows = session.execute(
        text(
            "SELECT kind, dependent_project_id, dependent_id, dependent_name "
            "FROM lodge_entity_type_dependents(:owner, :type)"
        ),
        {"owner": project_id, "type": type_name},
    ).all()
    names = _names(session, (row[1] for row in rows))
    return sorted(
        (
            TypeDependent(
                row[0],
                row[1],
                _display_name(names, row[1]),
                row[2],
                row[3] or "Restricted item",
            )
            for row in rows
        ),
        key=lambda item: (item.project_name.lower(), item.kind, item.name),
    )


def require_dependents_acknowledged(
    session: Session,
    *,
    project_id: uuid.UUID,
    type_name: str,
    acknowledged: bool,
    action: str,
) -> None:
    """Refuse to ``action`` a type other projects use until the caller has acknowledged them."""

    dependents = entity_type_dependents(session, project_id=project_id, type_name=type_name)
    if dependents and not acknowledged:
        used = ", ".join(
            f"{item.kind.replace('_', ' ')} {item.name!r} in {item.project_name}"
            for item in dependents
        )
        raise TypeDependentsError(
            f"Entity type {type_name!r} is used by other projects: {used}. "
            f"Repeat the request with acknowledge_dependents=true to {action} it anyway.",
            dependents=dependents,
        )


def require_type_dependents_acknowledged(
    session: Session, type_row: EntityTypeDefinition, acknowledged: bool, action: str
) -> None:
    """Refuse to ``action`` this type definition while unacknowledged projects use it.

    A definition without a project (a global type) has no owning project for
    other projects to depend on.
    """

    if type_row.project_id is not None:
        require_dependents_acknowledged(
            session,
            project_id=type_row.project_id,
            type_name=type_row.name,
            acknowledged=acknowledged,
            action=action,
        )


__all__ = [
    "ARCHIVE_REASONS",
    "GEOFENCE_ARCHIVED_REASON",
    "RETIRED_REASON",
    "SOURCE_DOCUMENT_REMOVED_REASON",
    "SOURCE_ROW_REMOVED_REASON",
    "ForeignLinksError",
    "InboundLinks",
    "TypeDependent",
    "TypeDependentsError",
    "describe_inbound_links",
    "entity_type_dependents",
    "inbound_links_by_project",
    "inbound_links_for_entities",
    "lift_foreign_link_tombstone",
    "lift_foreign_link_tombstones",
    "require_dependents_acknowledged",
    "require_no_cross_project_links",
    "require_no_inbound_links",
    "require_type_dependents_acknowledged",
    "retire_with_foreign_links",
    "tombstone_archived_with_inbound_links",
]
