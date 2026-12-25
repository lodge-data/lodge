"""What a new template version changes in the entity and relationship types an install bound.

Sockets are matched across versions by their template id, so a socket the
template renamed keeps its binding. For each socket the install bound or added,
the base version's type, the new version's type and the installer's type are
compared:

- A property or state the new version adds is added to the installer's type,
  under the installer's type name, unless that type already has it. One it
  already has with a different definition is listed for review.
- A property or state the new version removes or changes is listed for review
  and never applied: removing or retyping it could lose the installer's data.
- Other fields (display name, description, aliases, icon, color, summary card,
  bindings, inference settings) follow the template only on a type the install
  added and only when the installer has not changed the field since. On a type
  the installer bound to, those fields are the installer's own.
- A changed stratum, parent, endpoint or cardinality, a renamed type, a socket
  the new version drops, and a bound type the installer has since removed are
  listed for review.

Nothing here writes. ``apply_type_patches`` writes the additive changes through
the types' own update services.
"""

from __future__ import annotations

import dataclasses
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal

from sqlmodel import Session

from backend.models.knowledge.entity_type_definitions import PROPERTY_TEMPORAL
from backend.modules.app_templates.content import canonical_json
from backend.modules.app_templates.sockets import Ontology
from backend.modules.ontology.entity_types.crud import update_type_definition
from backend.modules.ontology.relationship_types import update_relationship_type
from backend.modules.projects.definition_copy.readers import Asset

TypeKind = Literal["entity type", "relationship type"]
Action = Literal["apply", "review"]

#: Fields that follow the template on an added type the installer has not changed.
_ENTITY_FIELDS = {
    "display_name": "display name",
    "description": "description",
    "type_aliases": "aliases",
    "icon": "icon",
    "color": "color",
    "summary_card": "summary card",
    "avatar_property": "avatar property",
    "geo_binding": "map placement",
    "geo_track_binding": "track binding",
    "time_binding": "time binding",
}
_RELATIONSHIP_FIELDS = {
    "display_name": "display name",
    "description": "description",
    "predicate_aliases": "aliases",
    "qualifier_discriminators": "qualifiers",
    "inference_enabled": "inference",
    "inference_policy": "inference policy",
}
#: Fields a change to which is always for review.
_ENTITY_STRUCTURE = {"stratum": "stratum", "parent_type": "parent type"}
_RELATIONSHIP_STRUCTURE = {
    "from_entity_type": "from type",
    "to_entity_type": "to type",
    "cardinality": "cardinality",
}


@dataclass(frozen=True)
class Socket:
    """One socket of the new version that the install already answered."""

    kind: TypeKind
    source_id: uuid.UUID
    base: Asset
    new: Asset
    #: The installer's type it resolves to, ``None`` when skipped.
    resolved: str | None
    #: The install added this type, so the template owns its fields.
    added: bool


@dataclass(frozen=True)
class TypeChange:
    kind: TypeKind
    socket: str
    #: The installer's type the change is about.
    target: str | None
    summary: str
    action: Action


@dataclass
class TypePatch:
    """The update one installer type gets: keyword arguments of its update service."""

    kind: TypeKind
    target_id: uuid.UUID
    target_name: str
    fields: dict[str, Any] = dataclasses.field(default_factory=dict)
    added_properties: list[str] = dataclasses.field(default_factory=list)
    added_states: list[str] = dataclasses.field(default_factory=list)


@dataclass
class TypeUpdate:
    changes: list[TypeChange]
    patches: list[TypePatch]
    #: The installer's types with every patch applied, for deciding fit.
    ontology: Ontology


def plan_type_changes(
    sockets: list[Socket],
    removed: list[tuple[TypeKind, Asset, str | None]],
    current: dict[TypeKind, dict[str, Asset]],
    target: Ontology,
) -> TypeUpdate:
    """``current`` holds the installer's types by name, as the definition readers read them.

    ``removed`` lists each socket the base version had and the new one does not,
    with what it resolved to.
    """
    changes: list[TypeChange] = []
    patches: list[TypePatch] = []
    for socket in sockets:
        if socket.resolved is None:
            continue
        mine = current[socket.kind].get(socket.resolved)
        if mine is None:
            continue
        patch = TypePatch(socket.kind, mine.source_id, socket.resolved)
        found = _socket_changes(socket, mine, patch)
        changes.extend(found)
        if patch.fields:
            patches.append(patch)
    for kind, asset, resolved in removed:
        if resolved is not None:
            changes.append(
                TypeChange(
                    kind,
                    asset.payload["name"],
                    resolved,
                    f"The template no longer uses {kind} {asset.payload['name']}. "
                    f"Your {resolved} is unchanged.",
                    "review",
                )
            )
    return TypeUpdate(changes, patches, _patched(target, patches))


def _socket_changes(socket: Socket, mine: Asset, patch: TypePatch) -> list[TypeChange]:
    base, new, own = socket.base.payload, socket.new.payload, mine.payload
    name = new["name"]
    changes: list[TypeChange] = []

    def note(summary: str, action: Action) -> None:
        changes.append(TypeChange(socket.kind, name, socket.resolved, summary, action))

    if base["name"] != name:
        note(
            f"The template renamed {base['name']} to {name}. Your {socket.resolved} keeps its "
            "name.",
            "review",
        )
    properties = _named_changes(
        "property", base["properties"], new["properties"], own["properties"], _same_property
    )
    if properties.added:
        patch.fields["properties"] = [
            *(own["properties"] or []),
            *({PROPERTY_TEMPORAL: False, **prop} for prop in properties.added),
        ]
        patch.added_properties = [prop["name"] for prop in properties.added]
    for prop in properties.added:
        note(f"Adds property {prop['name']} to {socket.resolved}.", "apply")
    for summary in properties.review:
        note(summary, "review")

    if socket.kind == "entity type":
        _state_changes(socket, base, new, own, patch, note)
        fields, structure = _ENTITY_FIELDS, _ENTITY_STRUCTURE
    else:
        fields, structure = _RELATIONSHIP_FIELDS, _RELATIONSHIP_STRUCTURE
    for field, label in structure.items():
        if canonical_json(base[field]) != canonical_json(new[field]):
            note(
                f"The template changed the {label} of {name}. Your {socket.resolved} keeps its "
                "own.",
                "review",
            )
    for field, label in fields.items():
        if canonical_json(base[field]) == canonical_json(new[field]) or canonical_json(
            own[field]
        ) == canonical_json(new[field]):
            continue
        if socket.added and canonical_json(own[field]) == canonical_json(base[field]):
            patch.fields[field] = new[field]
            note(f"Updates the {label} of {socket.resolved}.", "apply")
        elif socket.added:
            note(
                f"The template changed the {label} of {name}, and so did you. Yours is kept.",
                "review",
            )
        else:
            note(
                f"The template changed the {label} of {name}. Your {socket.resolved} keeps its "
                "own.",
                "review",
            )
    return changes


def _state_changes(
    socket: Socket,
    base: dict[str, Any],
    new: dict[str, Any],
    own: dict[str, Any],
    patch: TypePatch,
    note: Callable[[str, Action], None],
) -> None:
    base_config = base["operational_config"] or {}
    new_config = new["operational_config"] or {}
    own_config = own["operational_config"] or {}
    states = _named_changes(
        "state",
        base_config.get("states") or [],
        new_config.get("states") or [],
        own_config.get("states") or [],
        lambda left, right: canonical_json(left) == canonical_json(right),
    )
    config = dict(own_config)
    if states.added:
        config["states"] = [*(own_config.get("states") or []), *states.added]
        patch.added_states = [_entry_name(entry) for entry in states.added]
        for entry in states.added:
            note(f"Adds state {_entry_name(entry)} to {socket.resolved}.", "apply")
    for summary in states.review:
        note(summary, "review")
    for key in sorted((set(base_config) | set(new_config)) - {"states"}):
        before, after, mine = base_config.get(key), new_config.get(key), own_config.get(key)
        if canonical_json(before) == canonical_json(after) or canonical_json(
            mine
        ) == canonical_json(after):
            continue
        if key not in own_config or (
            socket.added and canonical_json(mine) == canonical_json(before)
        ):
            config[key] = after
            note(f"Updates the {key.replace('_', ' ')} of {socket.resolved}.", "apply")
        else:
            note(
                f"The template changed the {key.replace('_', ' ')} of {new['name']}. Your "
                f"{socket.resolved} keeps its own.",
                "review",
            )
    if config != own_config:
        patch.fields["operational_config"] = config


@dataclass
class _Named:
    added: list[Any]
    review: list[str]


def _named_changes(
    noun: str,
    base: list[Any],
    new: list[Any],
    own: list[Any],
    same: Callable[[Any, Any], bool],
) -> _Named:
    """Entries the new version adds (absent from the installer's type), and what to review."""
    base_by, new_by, own_by = (_by_name(entries) for entries in (base, new, own))
    found = _Named([], [])
    for name, entry in new_by.items():
        if name in base_by:
            continue
        if name not in own_by:
            found.added.append(entry)
        elif not same(own_by[name], entry):
            found.review.append(
                f"The template adds {noun} {name}, and yours already has a different {name}. "
                "Yours is kept."
            )
    for name, entry in base_by.items():
        if name not in new_by:
            if name in own_by:
                found.review.append(
                    f"The template removed {noun} {name}. Yours keeps it, with its data."
                )
        elif not same(entry, new_by[name]) and (
            name not in own_by or not same(own_by[name], new_by[name])
        ):
            found.review.append(f"The template changed {noun} {name}. Yours is kept as it is.")
    return found


def _entry_name(entry: Any) -> str:
    return entry if isinstance(entry, str) else str(entry.get("name"))


def _by_name(entries: list[Any]) -> dict[str, Any]:
    return {
        _entry_name(entry): entry
        for entry in entries
        if isinstance(entry, str)
        or (isinstance(entry, dict) and isinstance(entry.get("name"), str))
    }


def _same_property(left: dict[str, Any], right: dict[str, Any]) -> bool:
    return canonical_json({PROPERTY_TEMPORAL: False, **left}) == canonical_json(
        {PROPERTY_TEMPORAL: False, **right}
    )


def _patched(target: Ontology, patches: list[TypePatch]) -> Ontology:
    entities = dict(target.entity_types)
    links = dict(target.relationship_types)
    for patch in patches:
        if patch.kind == "entity type":
            shape = entities[patch.target_name]
            entities[patch.target_name] = dataclasses.replace(
                shape,
                properties=(*shape.properties, *patch.added_properties),
                states=(*shape.states, *patch.added_states),
            )
        else:
            link = links[patch.target_name]
            links[patch.target_name] = dataclasses.replace(
                link, properties=(*link.properties, *patch.added_properties)
            )
    return Ontology(
        entities,
        links,
        set(target.taken_entity_names),
        set(target.taken_relationship_names),
    )


def apply_type_patches(session: Session, patches: list[TypePatch]) -> None:
    """Write every patch through its type's update service. Does not commit."""
    for patch in patches:
        updated = (
            update_type_definition(session, type_id=patch.target_id, **patch.fields)
            if patch.kind == "entity type"
            else update_relationship_type(session, type_id=patch.target_id, **patch.fields)
        )
        if updated is None:
            raise LookupError(f"{patch.kind} {patch.target_name} no longer exists")


__all__ = [
    "Socket",
    "TypeChange",
    "TypePatch",
    "TypeUpdate",
    "apply_type_patches",
    "plan_type_changes",
]
