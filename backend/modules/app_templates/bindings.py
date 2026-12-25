"""The installer's answer for every socket, validated against the target project.

Each socket is bound to an existing type, added under its template name, or
skipped. Validation refuses, with every problem named at once: a socket left
unanswered or answered twice, a socket the template does not have, a bind to a
type the project lacks, an entity bind across strata, a relationship bind
whose endpoints do not accept the bound endpoint types, an add whose name the
project already uses (deprecated types included), an added type whose parent
is skipped, and a relationship bound or added while one of its endpoints is
skipped.

An update resolves the new version's sockets with the sockets the install
already answered marked ``established``: each is bound to the type it already
resolved to (or skipped), and its stratum and endpoints are not checked again,
because the template may have changed them. The update reports such changes
for review instead.
"""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, Field

from backend.models.knowledge.relationship_type_definitions import ENTITY_TYPE_WILDCARD
from backend.modules.app_templates.errors import AppTemplateError
from backend.modules.app_templates.sockets import Ontology, endpoint_accepts


class SocketChoice(BaseModel):
    bind: str | None = Field(default=None, description="Bind to this existing type.")
    add: bool = Field(default=False, description="Add the template's type under its name.")
    skip: bool = Field(default=False, description="Install nothing that names this socket.")


class InstallBindings(BaseModel):
    entity_types: dict[str, SocketChoice] = Field(default_factory=dict)
    relationship_types: dict[str, SocketChoice] = Field(default_factory=dict)


@dataclass(frozen=True)
class Bindings:
    """Socket name -> the target type name it resolves to, ``None`` when skipped."""

    entity_types: dict[str, str | None]
    relationship_types: dict[str, str | None]
    added_entity_types: frozenset[str]
    added_relationship_types: frozenset[str]
    #: The target's types plus every added type, under the names installed items use.
    resolved: Ontology

    def entity(self, name: str) -> str | None:
        """A socket's resolved name; names that are not sockets (the wildcard) pass through."""
        return self.entity_types[name] if name in self.entity_types else name

    def relationship(self, name: str) -> str | None:
        return self.relationship_types[name] if name in self.relationship_types else name

    def choices(self) -> dict[str, dict[str, dict[str, Any]]]:
        """The installer's answers, in the request's own form, for the install record."""

        def choice(name: str, resolved: str | None, added: frozenset[str]) -> dict[str, Any]:
            if resolved is None:
                return {"skip": True}
            if name in added:
                return {"add": True}
            return {"bind": resolved}

        return {
            "entity_types": {
                name: choice(name, value, self.added_entity_types)
                for name, value in self.entity_types.items()
            },
            "relationship_types": {
                name: choice(name, value, self.added_relationship_types)
                for name, value in self.relationship_types.items()
            },
        }


def _kind_of(choice: SocketChoice) -> str | None:
    picked = [
        kind
        for kind, chosen in (
            ("bind", choice.bind is not None),
            ("add", choice.add),
            ("skip", choice.skip),
        )
        if chosen
    ]
    return picked[0] if len(picked) == 1 else None


def _answers(
    label: str, sockets: list[str], answers: dict[str, SocketChoice], problems: list[str]
) -> dict[str, SocketChoice]:
    for name in sorted(set(answers) - set(sockets)):
        problems.append(f"The template has no {label} {name!r}.")
    valid: dict[str, SocketChoice] = {}
    for name in sockets:
        choice = answers.get(name)
        if choice is None:
            problems.append(f"Choose bind, add or skip for {label} {name!r}.")
        elif _kind_of(choice) is None:
            problems.append(
                f"{label.capitalize()} {name!r} must choose exactly one of bind, add or skip."
            )
        elif choice.bind is not None and not choice.bind.strip():
            problems.append(f"{label.capitalize()} {name!r} must name the type it binds to.")
        else:
            valid[name] = choice
    return valid


def resolve_bindings(
    template: Ontology,
    target: Ontology,
    request: InstallBindings,
    *,
    established: frozenset[str] = frozenset(),
) -> Bindings:
    """``established`` names sockets (entity or relationship) an earlier install answered."""
    problems: list[str] = []
    entity_answers = _answers(
        "entity type", list(template.entity_types), request.entity_types, problems
    )
    link_answers = _answers(
        "relationship type", list(template.relationship_types), request.relationship_types, problems
    )
    entities: dict[str, str | None] = {}
    added_entities: set[str] = set()
    for name, choice in entity_answers.items():
        socket = template.entity_types[name]
        if choice.skip:
            entities[name] = None
        elif choice.add:
            if name in target.taken_entity_names:
                problems.append(
                    f"Entity type {name!r} cannot be added: the project already has an entity "
                    f"type named {name!r}. Bind to it instead."
                )
            entities[name] = name
            added_entities.add(name)
        else:
            bound = (choice.bind or "").strip()
            shape = target.entity_types.get(bound)
            if shape is None:
                problems.append(
                    f"Entity type {name!r} cannot bind to {bound!r}: the project has no active "
                    "entity type of that name."
                )
            elif shape.stratum != socket.stratum and name not in established:
                problems.append(
                    f"Entity type {name!r} is {socket.stratum} and cannot bind to {bound!r}, "
                    f"which is {shape.stratum}."
                )
            entities[name] = bound
    for name in sorted(added_entities):
        parent = template.entity_types[name].parent
        if parent in template.entity_types and entities.get(parent, parent) is None:
            problems.append(
                f"Entity type {name!r} cannot be added without its parent type {parent!r}, "
                "which is skipped."
            )

    links: dict[str, str | None] = {}
    added_links: set[str] = set()
    for name, choice in link_answers.items():
        wanted = template.relationship_types[name]
        ends = [entities.get(end, end) for end in (wanted.from_type, wanted.to_type)]
        if choice.skip:
            links[name] = None
            continue
        if any(end is None for end in ends):
            skipped = [
                end
                for end in (wanted.from_type, wanted.to_type)
                if end in entities and entities[end] is None
            ]
            problems.append(
                f"Relationship type {name!r} links {wanted.from_type!r} to {wanted.to_type!r}; "
                f"{', '.join(repr(end) for end in skipped)} is skipped, so the relationship type "
                "must be skipped too."
            )
            links[name] = None
            continue
        from_type, to_type = str(ends[0]), str(ends[1])
        if choice.add:
            if name in target.taken_relationship_names:
                problems.append(
                    f"Relationship type {name!r} cannot be added: the project already has a "
                    f"relationship type named {name!r}. Bind to it instead."
                )
            links[name] = name
            added_links.add(name)
            continue
        bound = (choice.bind or "").strip()
        link = target.relationship_types.get(bound)
        if link is None:
            problems.append(
                f"Relationship type {name!r} cannot bind to {bound!r}: the project has no "
                "active relationship type of that name."
            )
        elif name not in established and not (
            endpoint_accepts(link.from_type, from_type) and endpoint_accepts(link.to_type, to_type)
        ):
            problems.append(
                f"Relationship type {name!r} cannot bind to {bound!r}: it links "
                f"{link.from_type!r} to {link.to_type!r}, not {from_type!r} to {to_type!r}."
            )
        links[name] = bound
    if problems:
        raise AppTemplateError(" ".join(problems))

    resolved = Ontology(
        dict(target.entity_types),
        dict(target.relationship_types),
        set(target.taken_entity_names),
        set(target.taken_relationship_names),
    )
    for name in sorted(added_entities):
        shape = template.entity_types[name]
        parent = entities.get(shape.parent, shape.parent) if shape.parent else None
        resolved.entity_types[name] = dataclasses.replace(shape, parent=parent)
    for name in sorted(added_links):
        added = template.relationship_types[name]
        resolved.relationship_types[name] = dataclasses.replace(
            added,
            from_type=_end(entities, added.from_type),
            to_type=_end(entities, added.to_type),
        )
    return Bindings(
        entity_types=entities,
        relationship_types=links,
        added_entity_types=frozenset(added_entities),
        added_relationship_types=frozenset(added_links),
        resolved=resolved,
    )


def _end(entities: dict[str, str | None], name: str) -> str:
    if name == ENTITY_TYPE_WILDCARD:
        return name
    return str(entities.get(name, name))
