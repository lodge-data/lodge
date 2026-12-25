"""Sockets: a template's entity and relationship types, and the types they can bind to.

Every entity type and relationship type of a template project is a socket. An
installer binds each one to a type of the target project, adds it, or skips
it. This module reads both sides as plain shapes (name, stratum, states,
declared properties, endpoints) and computes the suggested binding for each
socket, in the spec's order: same name, a type alias equal to the socket name,
the same display name ignoring case, otherwise none. A suggestion is always a
type the socket may bind to, so accepting every suggestion never fails
validation.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from functools import cached_property
from typing import Any

from sqlmodel import Session, select

from backend.core.ontology.branch_visibility import main_owned_clause
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.relationship_type_definitions import (
    ENTITY_TYPE_WILDCARD,
    RelationshipTypeDefinition,
)
from backend.modules.ontology.operations.object_state import state_pills_from_config
from backend.modules.projects.definition_copy.readers import Asset

#: The file in a template's app that binds each socket to a type, link or
#: action of the project the app runs in.
BINDINGS_FILE = "lodge.template.json"


@dataclass(frozen=True)
class TypeShape:
    id: uuid.UUID
    name: str
    display_name: str
    description: str | None
    stratum: str
    states: tuple[str, ...]
    properties: tuple[str, ...]
    aliases: tuple[str, ...]
    parent: str | None


@dataclass(frozen=True)
class LinkShape:
    id: uuid.UUID
    name: str
    display_name: str
    description: str | None
    from_type: str
    to_type: str
    properties: tuple[str, ...]
    aliases: tuple[str, ...]


@dataclass(frozen=True)
class NameIndex:
    """Type names by each alias and by casefolded display name, each list sorted."""

    by_alias: dict[str, list[str]]
    by_display: dict[str, list[str]]


def _name_index(shapes: dict[str, TypeShape] | dict[str, LinkShape]) -> NameIndex:
    by_alias: defaultdict[str, set[str]] = defaultdict(set)
    by_display: defaultdict[str, set[str]] = defaultdict(set)
    for name, shape in shapes.items():
        for alias in shape.aliases:
            by_alias[alias].add(name)
        by_display[shape.display_name.casefold()].add(name)
    return NameIndex(
        {alias: sorted(names) for alias, names in by_alias.items()},
        {display: sorted(names) for display, names in by_display.items()},
    )


@dataclass
class Ontology:
    """Active types by name.

    ``taken_*`` also holds deprecated names, which ``add`` may not reuse. The
    property, state and name indexes are computed on first use, so the types
    must not change once anything reads them.
    """

    entity_types: dict[str, TypeShape]
    relationship_types: dict[str, LinkShape]
    taken_entity_names: set[str] = field(default_factory=set)
    taken_relationship_names: set[str] = field(default_factory=set)

    @cached_property
    def _properties(self) -> dict[str, frozenset[str]]:
        """Per type: properties declared on it and on each of its ancestors."""
        found: dict[str, frozenset[str]] = {}
        for name in self.entity_types:
            names: set[str] = set()
            seen: set[str] = set()
            current: str | None = name
            while current is not None and current not in seen and current in self.entity_types:
                seen.add(current)
                shape = self.entity_types[current]
                names.update(shape.properties)
                current = shape.parent
            found[name] = frozenset(names)
        return found

    def properties_of(self, name: str) -> frozenset[str]:
        """Properties declared on the type and on each of its ancestors."""
        return self._properties.get(name, frozenset())

    def states_of(self, name: str) -> frozenset[str]:
        shape = self.entity_types.get(name)
        return frozenset(shape.states) if shape is not None else frozenset()

    @cached_property
    def _every_property(self) -> frozenset[str]:
        return frozenset(prop for names in self._properties.values() for prop in names)

    def every_property(self) -> frozenset[str]:
        return self._every_property

    @cached_property
    def _every_state(self) -> frozenset[str]:
        return frozenset(state for shape in self.entity_types.values() for state in shape.states)

    def every_state(self) -> frozenset[str]:
        return self._every_state

    @cached_property
    def every_relationship_property(self) -> frozenset[str]:
        """Every property any relationship type declares."""
        return frozenset(
            prop for link in self.relationship_types.values() for prop in link.properties
        )

    @cached_property
    def entity_index(self) -> NameIndex:
        return _name_index(self.entity_types)

    @cached_property
    def relationship_index(self) -> NameIndex:
        return _name_index(self.relationship_types)


def property_names(properties: Iterable[Any] | None) -> tuple[str, ...]:
    return tuple(
        str(item["name"])
        for item in properties or []
        if isinstance(item, dict) and isinstance(item.get("name"), str)
    )


def state_names_of(operational_config: dict[str, Any] | None) -> tuple[str, ...]:
    return tuple(str(pill["name"]) for pill in state_pills_from_config(operational_config))


def entity_shape_from_payload(asset: Asset) -> TypeShape:
    payload = asset.payload
    return TypeShape(
        id=asset.source_id,
        name=payload["name"],
        display_name=payload["display_name"],
        description=payload["description"],
        stratum=payload["stratum"],
        states=state_names_of(payload["operational_config"]),
        properties=property_names(payload["properties"]),
        aliases=tuple(payload["type_aliases"] or []),
        parent=payload["parent_type"] or None,
    )


def link_shape_from_payload(asset: Asset) -> LinkShape:
    payload = asset.payload
    return LinkShape(
        id=asset.source_id,
        name=payload["name"],
        display_name=payload["display_name"],
        description=payload["description"],
        from_type=payload["from_entity_type"],
        to_type=payload["to_entity_type"],
        properties=property_names(payload["properties"]),
        aliases=tuple(payload["predicate_aliases"] or []),
    )


def template_ontology(entity_types: list[Asset], relationship_types: list[Asset]) -> Ontology:
    entities = {asset.payload["name"]: entity_shape_from_payload(asset) for asset in entity_types}
    links = {asset.payload["name"]: link_shape_from_payload(asset) for asset in relationship_types}
    return Ontology(entities, links, set(entities), set(links))


def read_target_ontology(session: Session, project_id: uuid.UUID) -> Ontology:
    """The target project's Main types. Call inside the target's tenant scope on Main."""
    entity_rows = session.exec(
        select(EntityTypeDefinition)
        .where(EntityTypeDefinition.project_id == project_id)
        .where(main_owned_clause(EntityTypeDefinition.project_branch_id))
    ).all()
    link_rows = session.exec(
        select(RelationshipTypeDefinition)
        .where(RelationshipTypeDefinition.project_id == project_id)
        .where(main_owned_clause(RelationshipTypeDefinition.project_branch_id))
    ).all()
    entities = {
        row.name: TypeShape(
            id=row.id,
            name=row.name,
            display_name=row.display_name,
            description=row.description,
            stratum=row.stratum,
            states=state_names_of(row.operational_config),
            properties=property_names(row.properties),
            aliases=tuple(row.type_aliases or []),
            parent=row.parent_type or None,
        )
        for row in entity_rows
        if row.deprecated_at is None
    }
    links = {
        row.name: LinkShape(
            id=row.id,
            name=row.name,
            display_name=row.display_name,
            description=row.description,
            from_type=row.from_entity_type,
            to_type=row.to_entity_type,
            properties=property_names(row.properties),
            aliases=tuple(row.predicate_aliases or []),
        )
        for row in link_rows
        if row.deprecated_at is None
    }
    return Ontology(
        entities,
        links,
        {row.name for row in entity_rows},
        {row.name for row in link_rows},
    )


def endpoint_accepts(target_endpoint: str, resolved_endpoint: str) -> bool:
    """A bound relationship's endpoint accepts the socket's resolved endpoint type."""
    return target_endpoint in (ENTITY_TYPE_WILDCARD, resolved_endpoint)


def _first(candidates: list[str], accepts: Callable[[str], bool]) -> str | None:
    for name in candidates:
        if accepts(name):
            return name
    return None


def _ranked(
    socket_name: str, display_name: str, shapes: dict[str, Any], index: NameIndex
) -> list[str]:
    """Candidate names in suggestion order; ties within a step break by name."""
    same = [socket_name] if socket_name in shapes else []
    return [
        *same,
        *index.by_alias.get(socket_name, []),
        *index.by_display.get(display_name.casefold(), []),
    ]


def suggest_entity(socket: TypeShape, target: Ontology) -> str | None:
    return _first(
        _ranked(socket.name, socket.display_name, target.entity_types, target.entity_index),
        lambda name: target.entity_types[name].stratum == socket.stratum,
    )


def suggest_relationship(
    socket: LinkShape, target: Ontology, entity_suggestions: dict[str, str | None]
) -> str | None:
    """Only when both endpoints have a suggestion the relationship's endpoints accept."""
    from_type = entity_suggestions.get(socket.from_type, socket.from_type)
    to_type = entity_suggestions.get(socket.to_type, socket.to_type)
    if from_type is None or to_type is None:
        return None
    return _first(
        _ranked(
            socket.name,
            socket.display_name,
            target.relationship_types,
            target.relationship_index,
        ),
        lambda name: (
            endpoint_accepts(target.relationship_types[name].from_type, from_type)
            and endpoint_accepts(target.relationship_types[name].to_type, to_type)
        ),
    )


def socket_listing(template: Ontology, target: Ontology) -> dict[str, list[dict[str, Any]]]:
    """The sockets of one template with the suggested binding of each, for the catalog."""
    entity_suggestions = {
        name: suggest_entity(shape, target) for name, shape in template.entity_types.items()
    }
    return {
        "entity_types": [
            {
                "name": shape.name,
                "display_name": shape.display_name,
                "description": shape.description,
                "stratum": shape.stratum,
                "states": list(shape.states),
                "properties": sorted(template.properties_of(shape.name)),
                "suggestion": entity_suggestions[shape.name],
            }
            for shape in template.entity_types.values()
        ],
        "relationship_types": [
            {
                "name": shape.name,
                "display_name": shape.display_name,
                "description": shape.description,
                "from_entity_type": shape.from_type,
                "to_entity_type": shape.to_type,
                "suggestion": suggest_relationship(shape, target, entity_suggestions),
            }
            for shape in template.relationship_types.values()
        ],
    }


__all__ = [
    "LinkShape",
    "Ontology",
    "TypeShape",
    "endpoint_accepts",
    "read_target_ontology",
    "socket_listing",
    "suggest_entity",
    "suggest_relationship",
    "template_ontology",
]
