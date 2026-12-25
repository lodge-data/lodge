"""One pass over a template definition that renames its socket names and records what it names.

The structural readers (``operation_refs``, ``pipeline_refs``) visit every
place a definition names an entity type, relationship type, state or property.
At each type name they ask the ``Walk`` for the name to write, so the same pass
both records references (with renaming off) and produces the rebound
definition (with renaming on). A part of a definition the readers cannot read
structurally, such as code, prose, or an adapter's own configuration, is
collected whole as ``opaque`` content, where a socket name can only be found as
text and never rewritten.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from backend.models.knowledge.relationship_type_definitions import ENTITY_TYPE_WILDCARD
from backend.modules.app_templates.sockets import Ontology

ENTITY = "entity type"
RELATIONSHIP = "relationship type"
STATE = "state"
PROPERTY = "property"
RELATIONSHIP_PROPERTY = "relationship property"


@dataclass(frozen=True)
class Ref:
    """A name a definition uses. ``owner`` is the template type a state or property is on.

    ``owner`` is ``None`` when the definition decides the type at run time
    (a parameter, a wildcard endpoint, several queried types).
    """

    kind: str
    name: str
    owner: str | None = None


@dataclass
class Walk:
    template: Ontology
    rename_entity: Callable[[str], str] = field(default=lambda name: name)
    rename_relationship: Callable[[str], str] = field(default=lambda name: name)
    refs: list[Ref] = field(default_factory=list)
    opaque: list[Any] = field(default_factory=list)

    def entity(self, name: Any) -> Any:
        if not isinstance(name, str) or not name or name == ENTITY_TYPE_WILDCARD:
            return name
        self.refs.append(Ref(ENTITY, name))
        return self.rename_entity(name)

    def relationship(self, name: Any) -> Any:
        if not isinstance(name, str) or not name:
            return name
        self.refs.append(Ref(RELATIONSHIP, name))
        return self.rename_relationship(name)

    def state(self, name: Any, owner: Any) -> None:
        if isinstance(name, str) and name:
            self.refs.append(Ref(STATE, name, _owner(owner)))

    def prop(self, name: Any, owner: Any) -> None:
        if isinstance(name, str) and name:
            self.refs.append(Ref(PROPERTY, name, _owner(owner)))

    def relationship_prop(self, name: Any, relationship: Any) -> None:
        if isinstance(name, str) and name:
            self.refs.append(Ref(RELATIONSHIP_PROPERTY, name, _owner(relationship)))

    def keep_opaque(self, value: Any) -> None:
        if value not in (None, "", {}, []):
            self.opaque.append(value)

    def other_end(self, relationship: Any, end: str | None) -> str | None:
        """The type at the far end of ``relationship`` from ``end``, if the template fixes it."""
        if not isinstance(relationship, str):
            return None
        link = self.template.relationship_types.get(relationship)
        if link is None or end is None:
            return None
        if link.from_type == end:
            return _owner(link.to_type)
        if link.to_type == end:
            return _owner(link.from_type)
        return None


def _owner(name: Any) -> str | None:
    """A type name a definition fixes; ``None`` for a non-name, empty or the wildcard."""
    if not isinstance(name, str) or not name or name == ENTITY_TYPE_WILDCARD:
        return None
    return name


def entity_list(value: Any, walk: Walk) -> tuple[list[str], Any]:
    """The type names in a list of entity types, and the list with each rebound.

    A value that is not a list names no type and comes back unchanged.
    """
    if not isinstance(value, list):
        return [], value
    return [name for name in value if isinstance(name, str)], [walk.entity(name) for name in value]


def without(value: Any, handled: set[str]) -> Any:
    """``value`` minus the keys a structural reader already handled."""
    if not isinstance(value, dict):
        return value
    return {key: item for key, item in value.items() if key not in handled}
