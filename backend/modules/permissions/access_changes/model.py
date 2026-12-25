"""A compact picture of who can open which records, with a reason for each answer.

The same picture describes the live project and the preview of a drafted
change: every record's access requirement, and every person's keys with the
sentence that explains where each key came from. Visibility uses the access
engine's own test (``PrincipalGrants.permits``), so the picture agrees with
the database policy for the same requirements and grants.
"""

from __future__ import annotations

import hashlib
import uuid
from collections import defaultdict
from dataclasses import dataclass, field, replace
from typing import Any

from backend.modules.permissions.data_access.tuples import (
    AccessRequirements,
    PrincipalGrants,
    ScopeRequirement,
)


@dataclass(frozen=True)
class Group:
    """One kind of record people are counted against: 'athletes'."""

    key: str
    asset_kind: str
    entity_type: str | None
    singular: str
    plural: str

    def as_json(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "asset_kind": self.asset_kind,
            "entity_type": self.entity_type,
            "singular": self.singular,
            "plural": self.plural,
        }


@dataclass
class Person:
    kind: str
    principal_id: str
    name: str
    email: str | None = None
    role: str | None = None
    administrator: bool = False
    # Each key or whole dimension held, with why: "because Theo Harlan manages this {record}".
    keys: dict[uuid.UUID, str] = field(default_factory=dict)
    dimensions: dict[uuid.UUID, str] = field(default_factory=dict)

    @property
    def ref(self) -> str:
        return f"{self.kind}:{self.principal_id}"

    def bare(self) -> Person:
        """The same person holding nothing yet."""
        return replace(self, keys={}, dimensions={})

    def grants(self) -> PrincipalGrants:
        keys = frozenset(self.keys)
        return PrincipalGrants(keys, frozenset(self.dimensions), keys)

    def as_json(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "principal_id": self.principal_id,
            "name": self.name,
            "email": self.email,
            "role": self.role,
            "administrator": self.administrator,
            "keys": {str(key): reason for key, reason in self.keys.items()},
            "dimensions": {str(key): reason for key, reason in self.dimensions.items()},
        }

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> Person:
        return cls(
            kind=data["kind"],
            principal_id=data["principal_id"],
            name=data["name"],
            email=data.get("email"),
            role=data.get("role"),
            administrator=bool(data.get("administrator")),
            keys={uuid.UUID(key): reason for key, reason in data["keys"].items()},
            dimensions={uuid.UUID(key): reason for key, reason in data["dimensions"].items()},
        )


@dataclass
class AccessModel:
    groups: dict[str, Group] = field(default_factory=dict)
    # record id -> (name, group key, index into requirements, or None when open)
    records: dict[str, tuple[str, str, int | None]] = field(default_factory=dict)
    requirements: list[AccessRequirements] = field(default_factory=list)
    people: dict[str, Person] = field(default_factory=dict)
    marking_names: dict[str, str] = field(default_factory=dict)
    _index: dict[str, int] = field(default_factory=dict)

    def add_record(
        self, record_id: str, name: str, group: str, requirement: AccessRequirements | None
    ) -> None:
        if requirement is None or requirement.is_open:
            self.records[record_id] = (name, group, None)
            return
        signature = _signature(requirement)
        if signature not in self._index:
            self._index[signature] = len(self.requirements)
            self.requirements.append(requirement)
        self.records[record_id] = (name, group, self._index[signature])

    def totals(self) -> dict[str, int]:
        counts: dict[str, int] = defaultdict(int)
        for _, group, _ in self.records.values():
            counts[group] += 1
        return dict(counts)

    def visible(self) -> dict[str, set[str]]:
        """Every person's openable records, one permits() test per distinct requirement."""
        open_records = {rid for rid, (_, _, index) in self.records.items() if index is None}
        by_requirement: dict[int, list[str]] = defaultdict(list)
        for rid, (_, _, index) in self.records.items():
            if index is not None:
                by_requirement[index].append(rid)
        result: dict[str, set[str]] = {}
        for ref, person in self.people.items():
            held = person.grants()
            seen = set(open_records)
            for index, rids in by_requirement.items():
                if held.permits(self.requirements[index]):
                    seen.update(rids)
            result[ref] = seen
        return result

    def explain(self, person_ref: str, record_id: str) -> tuple[bool, str]:
        """Whether this person can open this record, and the one-line reason.

        The reason reads after "because": "Theo manages this athlete".
        """
        name, group, index = self.records[record_id]
        word = self.groups[group].singular
        if index is None:
            return True, f"this {word} is not restricted"
        person = self.people[person_ref]
        requirement = self.requirements[index]
        reasons: list[str] = []
        if requirement.opens_to_nobody:
            return False, f"nobody can open this {word} because a rule found no value on it"
        for scope in sorted(requirement.scopes, key=lambda item: str(item.dimension_id)):
            reason = _scope_reason(person, scope)
            if reason is None:
                return False, f"nothing they hold opens this {word}"
            # Grant reasons read "because ..."; callers put the "because" in their own sentence.
            reasons.append(reason.removeprefix("because "))
        for marking in sorted(requirement.markings, key=str):
            if marking not in person.keys:
                label = self.marking_names.get(str(marking), "a marking")
                return False, f"they are not cleared for {label}"
        unique = list(dict.fromkeys(reasons))
        return True, " and ".join(reason.replace("{record}", word) for reason in unique)

    def as_json(self) -> dict[str, Any]:
        return {
            "groups": [group.as_json() for group in self.groups.values()],
            "records": {rid: list(entry) for rid, entry in self.records.items()},
            "requirements": [requirement.canonical() for requirement in self.requirements],
            "people": [person.as_json() for person in self.people.values()],
            "marking_names": self.marking_names,
        }

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> AccessModel:
        model = cls(
            groups={
                group["key"]: Group(
                    group["key"],
                    group["asset_kind"],
                    group["entity_type"],
                    group["singular"],
                    group["plural"],
                )
                for group in data["groups"]
            },
            requirements=[_requirement(item) for item in data["requirements"]],
            marking_names=dict(data.get("marking_names", {})),
        )
        model.records = {
            rid: (entry[0], entry[1], entry[2]) for rid, entry in data["records"].items()
        }
        for person in data["people"]:
            loaded = Person.from_json(person)
            model.people[loaded.ref] = loaded
        return model


def visible_digest(record_ids: set[str]) -> str:
    """A short fingerprint of exactly which records a person sees."""
    return hashlib.sha256("\n".join(sorted(record_ids)).encode()).hexdigest()[:16]


def _scope_reason(person: Person, scope: ScopeRequirement) -> str | None:
    if scope.dimension_id in person.dimensions:
        return person.dimensions[scope.dimension_id]
    for key in sorted(scope.acceptable_keys, key=str):
        if key in person.keys:
            return person.keys[key]
    return None


def _signature(requirement: AccessRequirements) -> str:
    import json

    return json.dumps(requirement.canonical(), sort_keys=True)


def _requirement(data: dict[str, Any]) -> AccessRequirements:
    return AccessRequirements(
        frozenset(
            ScopeRequirement(
                uuid.UUID(scope["dimension_id"]),
                frozenset(uuid.UUID(key) for key in scope["acceptable_keys"]),
            )
            for scope in data["scopes"]
        ),
        frozenset(uuid.UUID(marking) for marking in data["markings"]),
    )


def requirement_from_tuple(scopes: list[dict[str, Any]], markings: list[Any]) -> AccessRequirements:
    """Read an ``access_tuples`` row into the engine's requirement type."""
    return _requirement({"scopes": scopes, "markings": [str(marking) for marking in markings]})
