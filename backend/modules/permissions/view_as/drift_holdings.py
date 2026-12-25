"""What opens a record and what a persona has toward it, in the project's own words.

A key never reads as its stored name. A key that stands for a record reads
as the people a grant rule links to that record ("People who manage Corin
Walden"). Any other key reads as who the grant rules give it to ("Everyone
with all-athlete access (Viewer, Editor and Admin)"). What a persona has is
said per dimension the record asks for: the records they hold there, then
what is missing, and a same-named record they hold instead, said once as a
possible duplicate.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from backend.core.authz.capabilities import CAPABILITY_SPECS
from backend.modules.permissions.access_changes.language import (
    Names,
    capability_phrase,
    joined,
    relation_phrase,
    stored_value,
)
from backend.modules.permissions.access_changes.model import Person
from backend.modules.permissions.data_access.rule_store import StoredRule
from backend.modules.permissions.data_access.rules import (
    ConstantValues,
    GrantRule,
    PrincipalSelector,
    RecordIdentity,
    RelatedValues,
)
from backend.modules.permissions.data_access.tuples import AccessRequirements

# Names listed per holding or gap before the rest read as "+N more".
SHOWN = 3


@dataclass(frozen=True)
class Wording:
    """What the sentences about keys need, read once per check."""

    names: Names
    rules: tuple[StoredRule, ...]
    # Per dimension, how a person comes to hold a record's key: "manages".
    verbs: dict[uuid.UUID, str]
    key_records: dict[uuid.UUID, uuid.UUID]
    key_values: dict[uuid.UUID, str]
    # A record's own name, without its kind: "Corin Walden".
    record_names: dict[uuid.UUID, str]

    def record_name(self, key: uuid.UUID) -> str:
        record = self.key_records.get(key)
        if record is not None and record in self.record_names:
            return self.record_names[record]
        return self.names.name(key)


def grant_verbs(rules: Iterable[StoredRule], names: Names) -> dict[uuid.UUID, str]:
    """Per dimension, how one person comes to hold a record's key: 'manages'."""
    verbs: dict[uuid.UUID, list[str]] = {}
    for stored in rules:
        rule = stored.rule
        if not stored.enabled or not isinstance(rule, GrantRule):
            continue
        if rule.selector.source != "linked_entity":
            continue
        for scope in rule.scopes:
            values = scope.values
            if not isinstance(values, RelatedValues) or not isinstance(
                values.value, RecordIdentity
            ):
                continue
            step = values.path[-1]
            phrase = relation_phrase(step.relationship_type)
            verb = phrase if step.direction == "outgoing" else f"is linked by {phrase}"
            verbs.setdefault(scope.dimension_id, [])
            if verb not in verbs[scope.dimension_id]:
                verbs[scope.dimension_id].append(verb)
    return {dimension: " or ".join(found) for dimension, found in verbs.items()}


def _plain(verb: str) -> str:
    """'manages' as people do it: 'manage'; 'is linked by' as 'are linked by'."""
    first, _, rest = verb.partition(" ")
    if first == "is":
        first = "are"
    elif first.endswith("s") and not first.endswith("ss"):
        first = first[:-1]
    return f"{first} {rest}".strip()


def _negated(verb: str) -> str:
    """'Doesn't manage', 'Isn't linked by', for each alternative of the verb."""
    parts = []
    for part in verb.split(" or "):
        if part.startswith("is "):
            parts.append(part.removeprefix("is "))
        else:
            parts.append(_plain(part))
    if verb.startswith("is "):
        return f"Isn't {' or '.join(parts)}"
    return f"Doesn't {' or '.join(parts)}"


def _capitalized(text: str) -> str:
    return text[:1].upper() + text[1:]


# Who holds a capability of each grade: built-in roles compose by grade, and a
# custom role that includes it is of the same level.
_GRADE_HOLDERS = {
    "read": "every project member",
    "write": "editor-level roles",
    "govern": "admin-level roles",
}


def _grantee(selector: PrincipalSelector, names: Names) -> tuple[str, str]:
    """Who a grant rule gives keys to, as (kind, name): ('role', 'Viewer')."""
    if selector.source == "role":
        return "role", names.roles.get(selector.selector_id, "a project role")  # type: ignore[arg-type]
    if selector.source == "group":
        return "group", names.groups.get(selector.selector_id, "a group")  # type: ignore[arg-type]
    if selector.source == "capability":
        capability = str(selector.required_capability)
        spec = CAPABILITY_SPECS.get(capability)  # type: ignore[call-overload]
        if spec is not None and spec.grade in _GRADE_HOLDERS:
            return "other", _GRADE_HOLDERS[spec.grade]
        return "other", f"people who can {capability_phrase(str(selector.required_capability))}"
    if selector.source == "linked_entity":
        return "other", "people linked to a record"
    if selector.source == "claim":
        return "other", "people whose sign-in details match"
    return "other", names.person(selector.principal_kind or "user", selector.principal_id or "")


def _gives(scope_values: Any, key: uuid.UUID, wording: Wording) -> str:
    """Whether a grant scope gives ``key``: 'always', 'sometimes' or ''."""
    if isinstance(scope_values, ConstantValues):
        value = wording.key_values.get(key)
        if value is None:
            return ""
        dimension = wording.names.key_dimensions.get(key)
        sensitive = wording.names.case_sensitive.get(dimension, False) if dimension else False
        given = {stored_value(item, sensitive) for item in scope_values.values}
        return "always" if stored_value(value, sensitive) in given else ""
    if isinstance(scope_values, RelatedValues) and isinstance(scope_values.value, RecordIdentity):
        return ""
    # Values read from a person's details or related fields: some holders only.
    return "sometimes"


@dataclass(frozen=True)
class Holders:
    """Who the grant rules give one key to."""

    # Given the key itself, by name: ('role', 'Viewer').
    named: tuple[tuple[str, str], ...]
    # Given the key when their own details match a rule: rule names.
    matching: tuple[tuple[tuple[str, str], str], ...]
    # Given every key of its dimension.
    whole: tuple[tuple[str, str], ...]


def holders(key: uuid.UUID, wording: Wording) -> Holders:
    dimension = wording.names.key_dimensions.get(key)
    named: list[tuple[str, str]] = []
    matching: list[tuple[tuple[str, str], str]] = []
    whole: list[tuple[str, str]] = []
    for stored in wording.rules:
        rule = stored.rule
        if not stored.enabled or not isinstance(rule, GrantRule):
            continue
        grantee = _grantee(rule.selector, wording.names)
        for scope in rule.scopes:
            if scope.dimension_id != dimension:
                continue
            if scope.whole_dimension:
                if grantee not in whole:
                    whole.append(grantee)
                continue
            gives = _gives(scope.values, key, wording)
            if gives == "always" and grantee not in named:
                named.append(grantee)
            elif gives == "sometimes" and (grantee, stored.name) not in matching:
                matching.append((grantee, stored.name))
    return Holders(tuple(named), tuple(matching), tuple(whole))


def _all_access(dimension_name: str) -> str:
    """Every key of a dimension: 'all-athlete access', or 'all Athlete access' when the
    dimension is already named as access."""
    if dimension_name.casefold().endswith("access"):
        return f"all {dimension_name}"
    return f"all-{dimension_name} access"


def _either(names: list[str]) -> str:
    """'A', 'A or B', 'A, B or C'."""
    if len(names) <= 2:
        return " or ".join(names)
    return f"{', '.join(names[:-1])} or {names[-1]}"


def _short(grantees: Iterable[tuple[str, str]]) -> str:
    """The grantees as a short list: 'Viewer, Editor and Admin'."""
    return joined(sorted(name for _, name in grantees))


# The order options are listed in, and each kind's icon in the UI.
_OPTION_ORDER = ("relation", "role", "group", "person", "match", "all", "none")


def _option(kind: str, text: str) -> dict[str, str]:
    return {"kind": kind, "text": text}


def options(key: uuid.UUID, wording: Wording) -> list[dict[str, str]]:
    """The ways to hold one key, one per line: a role, a group, a rule match, all access."""
    dimension = wording.names.key_dimensions.get(key)
    verb = wording.verbs.get(dimension) if dimension else None
    if key in wording.key_records and verb:
        return [_option("relation", f"People who {_plain(verb)} {wording.record_name(key)}")]
    found = holders(key, wording)
    roles = sorted(name for kind, name in found.named if kind == "role")
    groups = sorted(name for kind, name in found.named if kind == "group")
    said = []
    if roles:
        said.append(_option("role", f"{_either(roles)} role"))
    if groups:
        said.append(_option("group", f"Member of {_either(groups)}"))
    said += [
        _option("person", _capitalized(name))
        for kind, name in sorted(found.named)
        if kind not in ("role", "group")
    ]
    said += [_option("match", f'A match for the rule "{rule}"') for _, rule in found.matching]
    if found.whole:
        everything = _capitalized(_all_access(wording.names.name(dimension)))
        said.append(_option("all", f"{everything} ({_short(found.whole)})"))
    if not said:
        name = wording.names.name(dimension)
        said.append(_option("none", f"Nobody yet: no grant rule gives this {name} access"))
    return said


def requires(requirement: AccessRequirements | None, wording: Wording) -> list[dict[str, Any]]:
    """What opens a record: every group is needed, any one option of a group is enough."""
    names = wording.names
    if requirement is None or requirement.is_open:
        return [{"dimension": None, "any_of": [_option("open", "Anyone who can open the project")]}]
    if requirement.opens_to_nobody:
        nobody = _option("none", "Nobody: a rule found no value on this record")
        return [{"dimension": None, "any_of": [nobody]}]
    groups: list[dict[str, Any]] = []
    for scope in sorted(requirement.scopes, key=lambda item: names.name(item.dimension_id)):
        unique = {
            item["text"]: item for key in scope.acceptable_keys for item in options(key, wording)
        }
        items = sorted(
            unique.values(),
            key=lambda item: (_OPTION_ORDER.index(item["kind"]), item["text"].casefold()),
        )
        groups.append({"dimension": names.name(scope.dimension_id), "any_of": items})
    for marking in sorted(requirement.markings, key=names.name):
        clearance = _option("clearance", f"Clearance for {names.name(marking)}")
        groups.append({"dimension": None, "any_of": [clearance]})
    return groups


def _line(kind: str, text: str, record: uuid.UUID | None = None) -> dict[str, Any]:
    return {"kind": kind, "text": text, "record_id": str(record) if record else None}


def _shown(names: list[str]) -> dict[str, Any]:
    return {"names": names[:SHOWN], "more": max(len(names) - SHOWN, 0)}


def _dimension_holds(
    person: Person,
    dimension: uuid.UUID,
    accepted: frozenset[uuid.UUID],
    wording: Wording,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """What the persona holds in one dimension, and the lines that say how it bears."""
    names = wording.names
    dimension_name = names.name(dimension)
    verb = wording.verbs.get(dimension)
    held = [key for key in person.keys if names.key_dimensions.get(key) == dimension]
    wanted = {wording.record_name(key) for key in accepted if key in wording.key_records}
    duplicates = sorted(
        (
            key
            for key in held
            if key not in accepted
            and key in wording.key_records
            and wording.record_name(key) in wanted
        ),
        key=wording.record_name,
    )
    records = sorted(
        (
            wording.record_name(key)
            for key in held
            if key in wording.key_records and key not in duplicates
        ),
        key=str.casefold,
    )
    others = sorted(
        (names.name(key) for key in held if key not in wording.key_records), key=str.casefold
    )
    summary = []
    if verb or records:
        summary.append({"verb": verb or "holds", **_shown(records)})
    if others:
        summary.append({"verb": "holds", **_shown(others)})
    if not summary and dimension not in person.dimensions:
        summary.append({"verb": "holds", **_shown([])})
    lines: list[dict[str, Any]] = []
    if dimension in person.dimensions:
        lines.append(_line("opens", f"Has {_all_access(dimension_name)}"))
    opening = sorted(set(held) & accepted, key=wording.record_name)
    for key in opening:
        if key in wording.key_records:
            lines.append(
                _line("opens", f"{_capitalized(verb or 'holds')} {wording.record_name(key)}")
            )
        elif not any(line["text"] == "Has one of these" for line in lines):
            lines.append(_line("opens", "Has one of these"))
    if not opening and dimension not in person.dimensions:
        # A record key is the one relevant way for this persona and is said by name;
        # the other options are listed under "To open it" and lacked as a whole.
        lacking = sorted(
            (key for key in accepted if key in wording.key_records), key=wording.record_name
        )
        for key in lacking[:SHOWN]:
            lines.append(_line("miss", _missing(key, dimension, wording)))
        if len(lacking) > SHOWN:
            lines.append(_line("miss", f"+{len(lacking) - SHOWN} more"))
        if any(key not in wording.key_records for key in accepted):
            rest = "Has none of the other options" if lacking else "Has none of these"
            lines.append(_line("miss", rest))
    for key in duplicates:
        name = wording.record_name(key)
        lines.append(
            _line(
                "duplicate",
                f'{_capitalized(verb or "holds")} a different "{name}" record (possible duplicate)',
                wording.key_records[key],
            )
        )
    return summary, lines


def _missing(key: uuid.UUID, dimension: uuid.UUID, wording: Wording) -> str:
    """The record key the persona lacks, by the relation that would give it."""
    verb = wording.verbs.get(dimension)
    if verb:
        return f"{_negated(verb)} {wording.record_name(key)}"
    return f"Doesn't hold {wording.record_name(key)}"


def holds(
    person: Person, requirement: AccessRequirements | None, wording: Wording
) -> dict[str, Any]:
    """What the persona has toward a record, in the dimensions the record asks for.

    ``held`` lists what they hold per dimension ("manages: Tamsin Marsh,
    Bastian Crewe"); ``lines`` say what opens it, what is missing ("Doesn't
    manage Corin Walden") and a same-named record held instead.
    """
    held: list[dict[str, Any]] = []
    lines: list[dict[str, Any]] = []
    if requirement is None or requirement.is_open:
        return {"held": held, "lines": lines}
    names = wording.names
    for scope in sorted(requirement.scopes, key=lambda item: names.name(item.dimension_id)):
        summary, said = _dimension_holds(person, scope.dimension_id, scope.acceptable_keys, wording)
        held += summary
        lines += said
    for marking in sorted(requirement.markings, key=names.name):
        if marking in person.keys:
            lines.append(_line("opens", f"Has clearance for {names.name(marking)}"))
        else:
            lines.append(_line("miss", f"Has no clearance for {names.name(marking)}"))
    return {"held": held, "lines": lines}


__all__ = ["Wording", "grant_verbs", "holders", "holds", "options", "requires"]
