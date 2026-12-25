"""Say what an access rule does, and why a person can open a record, in plain English.

Approvers check a change by reading sentences such as "Theo Harlan can open
this athlete because Theo Harlan manages this athlete", never rule syntax. The
sentences are built only from the project's own names: entity type display
names, relationship types, role names and capability descriptions.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.core.authz.capabilities import CAPABILITY_SPECS
from backend.core.ontology.branch_visibility import main_owned_sql
from backend.modules.assets.registry import get_kind
from backend.modules.assets.types import AssetKind
from backend.modules.permissions.data_access.dimension_names import (
    dimension_named_by,
    key_in_project,
)
from backend.modules.permissions.data_access.record_keys import key_names
from backend.modules.permissions.data_access.rules import (
    AlternativeValues,
    ClaimValues,
    ClassificationRule,
    ConstantValues,
    FieldPredicate,
    FieldValues,
    GrantRule,
    IdentifierValues,
    RecordIdentity,
    RelatedValues,
    RelationshipStep,
    ScopeOption,
)

_PREPOSITIONS = ("of", "for", "to", "by", "with", "in", "on", "from")


_IRREGULAR_PLURALS = {
    "child": "children",
    "criterion": "criteria",
    "man": "men",
    "person": "people",
    "phenomenon": "phenomena",
    "woman": "women",
}


def plural(noun: str) -> str:
    """The plural of a type name, made on its head noun.

    "Evaluation criterion (Acme shared sheets)" becomes "Evaluation criteria (Acme
    shared sheets)" and "line item of invoice" becomes "line items of invoice".
    """
    head, qualifier = noun, ""
    if head.endswith(")") and " (" in head:
        cut = head.index(" (")
        head, qualifier = head[:cut], head[cut:]
    words = head.split(" ")
    for index, word in enumerate(words[1:], start=1):
        if word.lower() in _PREPOSITIONS:
            head, qualifier = " ".join(words[:index]), f" {' '.join(words[index:])}{qualifier}"
            break
    *before, last = head.split(" ")
    return " ".join([*before, _plural_word(last)]) + qualifier


def _plural_word(word: str) -> str:
    irregular = _IRREGULAR_PLURALS.get(word.lower())
    if irregular is not None:
        return irregular.capitalize() if word[:1].isupper() else irregular
    if word.endswith(("s", "x", "ch", "sh")):
        return f"{word}es"
    if word.endswith("y") and word[-2:-1] not in ("a", "e", "i", "o", "u"):
        return f"{word[:-1]}ies"
    return f"{word}s"


def joined(names: list[str]) -> str:
    """'A', 'A and B', 'A, B and C'."""
    if len(names) <= 2:
        return " and ".join(names)
    return f"{', '.join(names[:-1])} and {names[-1]}"


def humanize(identifier: str) -> str:
    return identifier.replace("_", " ").replace("-", " ").strip().lower()


def capability_phrase(capability: str) -> str:
    """'project.member.manage' -> 'add, remove, and re-role project members'."""
    spec = CAPABILITY_SPECS.get(capability)  # type: ignore[call-overload]
    if spec is None:
        return f"use {capability}"
    sentence = spec.description.split(";")[0].strip().rstrip(".")
    return sentence[:1].lower() + sentence[1:]


def relation_phrase(relationship_type: str) -> str:
    """A relationship read as a verb phrase: 'manages', 'is parent of'."""
    words = humanize(relationship_type)
    return f"is {words}" if words.split(" ")[-1] in _PREPOSITIONS else words


@dataclass(frozen=True)
class Names:
    """The project's own words for everything a rule or grant names."""

    vocabulary: Mapping[uuid.UUID, str]
    types: Mapping[str, str]
    roles: Mapping[uuid.UUID, str]
    groups: Mapping[uuid.UUID, str]
    people: Mapping[str, str]
    key_dimensions: Mapping[uuid.UUID, uuid.UUID]
    # Each relationship type's (from, to) entity types, to name the record a path reaches.
    relationship_ends: Mapping[str, tuple[str, str]] = field(default_factory=dict)
    # A key's name by its dimension and stored value, so a listed value reads as the
    # key it is ("Austin Assembly"), never as the raw value ('FAC-AUS').
    key_values: Mapping[tuple[uuid.UUID, str], str] = field(default_factory=dict)
    case_sensitive: Mapping[uuid.UUID, bool] = field(default_factory=dict)

    def type_name(self, entity_type: str | None, asset_kind: str | None = None) -> str:
        if entity_type:
            return self.types.get(entity_type, humanize(entity_type))
        if asset_kind:
            return get_kind(AssetKind(asset_kind)).display_name.lower()
        return "record"

    def name(self, identifier: uuid.UUID | None) -> str:
        return self.vocabulary.get(identifier, "an unnamed key") if identifier else "a key"

    def person(self, kind: str, principal_id: str) -> str:
        return self.people.get(f"{kind}:{principal_id}", "This person")


def load_names(
    session: Session, project_id: uuid.UUID, people: Mapping[str, str] | None = None
) -> Names:
    dimensions = session.execute(
        text(
            "SELECT id, name, case_sensitive FROM access_dimensions WHERE "
            f"{dimension_named_by('id', ':project')}"
        ),
        {"project": project_id},
    ).all()
    vocabulary: dict[uuid.UUID, str] = {identifier: name for identifier, name, _ in dimensions}
    case_sensitive = {identifier: sensitive for identifier, _, sensitive in dimensions}
    keys = session.execute(
        text(
            "SELECT id, dimension_id, value FROM access_keys "
            f"WHERE {key_in_project('id', ':project')}"
        ),
        {"project": project_id},
    ).all()
    key_dimensions: dict[uuid.UUID, uuid.UUID] = {key: dimension for key, dimension, _ in keys}
    # A key made from a record id reads as the record's name, never as the id.
    vocabulary.update(key_names(session, project_id))
    key_values = {
        (dimension, value): vocabulary[key] for key, dimension, value in keys if key in vocabulary
    }
    types = {
        name: label
        for name, label in session.execute(
            text(
                "SELECT d.name, lower(d.display_name) FROM entity_type_definitions d "
                "WHERE d.project_id = :project AND "
                f"{main_owned_sql('d', table='entity_type_definitions')}"
            ),
            {"project": project_id},
        ).all()
    }
    roles = {
        identifier: name
        for identifier, name in session.execute(
            text(
                "SELECT r.id, r.name FROM role_definitions r JOIN projects p ON p.id = :project "
                "WHERE (r.tenant_id IS NOT DISTINCT FROM p.tenant_id OR r.tenant_id IS NULL) "
                "AND (r.project_id IS NULL OR r.project_id = :project)"
            ),
            {"project": project_id},
        ).all()
    }
    groups = {
        identifier: name
        for identifier, name in session.execute(
            text(
                "SELECT g.id, g.name FROM groups g JOIN projects p ON p.id = :project "
                "WHERE g.tenant_id IS NOT DISTINCT FROM p.tenant_id"
            ),
            {"project": project_id},
        ).all()
    }
    relationship_ends = {
        name: (from_type, to_type)
        for name, from_type, to_type in session.execute(
            text(
                "SELECT d.name, d.from_entity_type, d.to_entity_type "
                "FROM relationship_type_definitions d WHERE d.project_id = :project AND "
                f"{main_owned_sql('d', table='relationship_type_definitions')}"
            ),
            {"project": project_id},
        ).all()
    }
    return Names(
        vocabulary,
        types,
        roles,
        groups,
        dict(people or {}),
        key_dimensions,
        relationship_ends,
        key_values,
        case_sensitive,
    )


def _path(steps: Iterable[RelationshipStep]) -> str:
    return ", then ".join(
        f"{relation_phrase(step.relationship_type)}"
        if step.direction == "outgoing"
        else f"is the target of {humanize(step.relationship_type)}"
        for step in steps
    )


def _value(value: object, names: Names, record_word: str) -> str:
    if isinstance(value, ConstantValues):
        return " or ".join(f"'{item}'" for item in value.values)
    if isinstance(value, RecordIdentity):
        return f"the {record_word}'s own key"
    if isinstance(value, FieldValues):
        return f"the {record_word}'s {humanize('.'.join(value.path[-1:]))}"
    if isinstance(value, IdentifierValues):
        return f"the key from the {record_word}'s identifier"
    if isinstance(value, ClaimValues):
        return f"the key named by their sign-in {humanize(value.path[-1])}"
    if isinstance(value, RelatedValues):
        reached = _reached_type(value.path, names)
        if reached is None:
            target = _value(value.value, names, "related record")
            return f"{target} for every record that {_path(value.path)}"
        if isinstance(value.value, RecordIdentity):
            return f"the linked {reached}"
        return _value(value.value, names, f"linked {reached}")
    if isinstance(value, AlternativeValues):
        return " or ".join(_option(option, names, record_word) for option in value.any_of)
    return "a key"


def _reached_type(path: tuple[RelationshipStep, ...], names: Names) -> str | None:
    """The kind of record a relationship path ends on, when the project defines it."""
    ends = names.relationship_ends.get(path[-1].relationship_type)
    if ends is None:
        return None
    reached = ends[1] if path[-1].direction == "outgoing" else ends[0]
    return names.type_name(reached) if reached and reached != "*" else None


def _terms(option: ScopeOption, names: Names, record_word: str) -> list[str]:
    """An option's keys in words, once each: several paths often reach the same record."""
    return list(dict.fromkeys(_value(item, names, record_word) for item in option.all_of))


def _option_items(option: ScopeOption, names: Names, record_word: str) -> list[str]:
    """An option as the items any one of which opens a record: each key of an ``any``
    option on its own, an ``all`` option's keys as one item."""
    terms = _terms(option, names, record_word)
    if option.match == "any" or len(terms) == 1:
        return terms
    return [" and ".join(terms)]


def _option(option: ScopeOption, names: Names, record_word: str) -> str:
    items = _option_items(option, names, record_word)
    return items[0] if len(items) == 1 else "any one of " + " or ".join(items)


def _subjects(rule: ClassificationRule, names: Names) -> str:
    """'agreements, invoices and payments' for the records a rule covers."""
    if rule.selector.entity_types:
        subjects = sorted(plural(names.type_name(name)) for name in rule.selector.entity_types)
    else:
        kinds = sorted(kind.value for kind in rule.selector.asset_kinds)
        subjects = [plural(names.type_name(None, kind)) for kind in kinds]
    return joined(subjects)


def _condition(predicate: FieldPredicate, names: Names) -> str:
    """'of every type except agreements and invoices', 'whose status is open'."""
    if tuple(predicate.path) == ("entity_type",):
        kinds = joined(sorted(plural(names.type_name(str(item))) for item in predicate.values))
        if predicate.operator == "not_in":
            return f"of every type except {kinds}"
        return f"that are {kinds}"
    field = humanize(str(predicate.path[-1]))
    if predicate.operator == "exists":
        return f"that have {_article(field)} {field}"
    quoted = [f"'{item}'" for item in predicate.values]
    values = quoted[0] if len(quoted) == 1 else f"{', '.join(quoted[:-1])} or {quoted[-1]}"
    negation = "not " if predicate.operator == "not_in" else ""
    return f"whose {field} is {negation}{values}"


def _records(rule: ClassificationRule, names: Names) -> str:
    """The records a rule covers, with its conditions in words."""
    conditions = [_condition(predicate, names) for predicate in rule.selector.conditions]
    subjects = _subjects(rule, names)
    return f"{subjects} {joined(conditions)}" if conditions else subjects


def outline_rule(rule: ClassificationRule | GrantRule, names: Names) -> dict[str, Any] | None:
    """A rule with one way of scoping as a heading and a list of the keys that each open it.

    Only rules where any one listed key is enough get an outline. A rule that needs
    several keys together, a clearance, or covers only some properties keeps its
    full sentence, because a list would read as if any one item were enough.
    """
    if not isinstance(rule, ClassificationRule) or rule.markings or rule.properties:
        return None
    if len(rule.scopes) != 1:
        return None
    scope = rule.scopes[0]
    values = scope.values
    items: list[str] = []
    if isinstance(values, AlternativeValues):
        for option in values.any_of:
            items.extend(_option_items(option, names, "record"))
    elif scope.match == "all":
        return None
    else:
        items.append(_value(values, names, "record"))
    items = list(dict.fromkeys(items))
    if len(items) < 2:
        # One key reads better as the rule's sentence than as a list of one.
        return None
    what = _records(rule, names)
    heading = f"{what[:1].upper()}{what[1:]} open to people who hold any one of these in "
    return {
        "heading": f"{heading}{names.name(scope.dimension_id)}:",
        "items": items,
    }


def describe_rule(rule: ClassificationRule | GrantRule, names: Names) -> str:
    if isinstance(rule, ClassificationRule):
        what = _records(rule, names)
        needs = [
            f"{_scope_value(scope, names, 'record')} in {names.name(scope.dimension_id)}"
            for scope in rule.scopes
        ]
        needs += [
            f"clearance for {names.name(marking)}" for marking in sorted(rule.markings, key=str)
        ]
        holders = f"Only people who hold {' and '.join(needs)}"
        if rule.properties:
            # A rule over some properties leaves the record open and hides only
            # those values, so the sentence names them instead of the record.
            fields = joined([humanize(name) for name in sorted(rule.properties)])
            return f"{holders} can see the {fields} on {what}."
        return f"{holders} can open {what}."
    who = _grantee(rule, names)
    gives = [
        f"every key in {names.name(scope.dimension_id)}"
        if scope.whole_dimension
        else f"{_scope_value(scope, names, 'linked record')} in {names.name(scope.dimension_id)}"
        for scope in rule.scopes
    ]
    gives += [
        f"clearance for {names.name(marking)}" for marking in sorted(rule.clearances, key=str)
    ]
    verb = "get" if rule.selector.source in _GROUP_SELECTORS else "gets"
    return f"{who} {verb} {' and '.join(gives)}."


# Selectors that name a set of people; any other names one person.
_GROUP_SELECTORS = frozenset({"role", "group", "capability", "linked_entity", "claim"})


def _scope_value(scope: Any, names: Names, record_word: str) -> str:
    """A scope's values in words, with listed values read as their keys' names when known."""
    values = scope.values
    if isinstance(values, ConstantValues):
        sensitive = names.case_sensitive.get(scope.dimension_id, False)
        named = [
            names.key_values.get((scope.dimension_id, stored_value(value, sensitive)))
            for value in values.values
        ]
        if all(named):
            return " or ".join(name for name in named if name)
    return _value(values, names, record_word)


def stored_value(value: object, case_sensitive: bool) -> str:
    """A value as keys store it: trimmed and, unless the dimension keeps case, folded."""
    stored = str(value).strip()
    return stored if case_sensitive else stored.casefold()


def _grantee(rule: GrantRule, names: Names) -> str:
    selector = rule.selector
    if selector.source == "role":
        return f"People with the {names.roles.get(selector.selector_id, 'named')} role"  # type: ignore[arg-type]
    if selector.source == "group":
        return f"Members of {names.groups.get(selector.selector_id, 'the named group')}"  # type: ignore[arg-type]
    if selector.source == "capability":
        return f"People who can {capability_phrase(str(selector.required_capability))}"
    if selector.source == "linked_entity":
        return "People linked to a record"
    if selector.source == "claim":
        return "People whose sign-in details match"
    return names.person(selector.principal_kind or "user", selector.principal_id or "")


def _article(word: str) -> str:
    return "an" if word[:1].lower() in "aeiou" else "a"


def grant_reason(
    rule: GrantRule | None,
    names: Names,
    *,
    person: str,
    dimension_id: uuid.UUID,
    whole_dimension: bool,
) -> str:
    """Why one person holds what opens a record, with ``{record}`` for the record's word.

    'because Theo Harlan manages this {record}', 'because they are a Viewer'.
    """
    if rule is None:
        return "because it was shared with them"
    selector = rule.selector
    if selector.source == "linked_entity":
        related = next(
            (
                scope.values
                for scope in rule.scopes
                if scope.dimension_id == dimension_id
                and isinstance(scope.values, RelatedValues)
                and isinstance(scope.values.value, RecordIdentity)
            ),
            None,
        )
        if related is None:
            return f"because of the records linked to {person}"
        if len(related.path) == 1 and related.path[0].direction == "outgoing":
            verb = relation_phrase(related.path[0].relationship_type)
            return f"because {person} {verb} this {{record}}"
        if len(related.path) == 1:
            relation = relation_phrase(related.path[0].relationship_type)
            return f"because this {{record}} {relation} {person}"
        return f"because {person} is connected to this {{record}} ({_path(related.path)})"
    if selector.source == "role":
        role = names.roles.get(selector.selector_id, "project role")  # type: ignore[arg-type]
        return f"because they are {_article(role)} {role}"
    if selector.source == "capability":
        return f"because they can {capability_phrase(str(selector.required_capability))}"
    if selector.source == "group":
        group = names.groups.get(selector.selector_id, "a group")  # type: ignore[arg-type]
        return f"because they belong to {group}"
    if selector.source == "claim":
        return "because of their sign-in details"
    scope_word = "every {record}" if whole_dimension else "this {record}"
    return f"because they were given {scope_word} directly"
