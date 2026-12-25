"""Canonical access requirements: alternatives within a clause, all clauses required."""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterable
from dataclasses import dataclass, field


@dataclass(frozen=True)
class ScopeRequirement:
    dimension_id: uuid.UUID
    acceptable_keys: frozenset[uuid.UUID]


@dataclass(frozen=True)
class AccessRequirements:
    scopes: frozenset[ScopeRequirement] = field(default_factory=frozenset)
    markings: frozenset[uuid.UUID] = field(default_factory=frozenset)

    @property
    def is_open(self) -> bool:
        return not self.scopes and not self.markings

    @property
    def opens_to_nobody(self) -> bool:
        """A scope accepts no key (its rule found no value), so no grant can satisfy it."""
        return any(not scope.acceptable_keys for scope in self.scopes)

    def canonical(self) -> dict:
        scopes = [
            {
                "dimension_id": str(scope.dimension_id),
                "acceptable_keys": sorted(str(key) for key in scope.acceptable_keys),
            }
            for scope in self.scopes
        ]
        return {
            "scopes": sorted(scopes, key=lambda value: json.dumps(value, sort_keys=True)),
            "markings": sorted(str(marking) for marking in self.markings),
        }


@dataclass(frozen=True)
class PrincipalGrants:
    keys: frozenset[uuid.UUID] = field(default_factory=frozenset)
    dimensions: frozenset[uuid.UUID] = field(default_factory=frozenset)
    clearances: frozenset[uuid.UUID] = field(default_factory=frozenset)

    def permits(self, requirements: AccessRequirements) -> bool:
        return requirements.markings <= self.clearances and all(
            bool(scope.acceptable_keys)
            and (scope.dimension_id in self.dimensions or bool(scope.acceptable_keys & self.keys))
            for scope in requirements.scopes
        )


def combine_requirements(inputs: Iterable[AccessRequirements]) -> AccessRequirements:
    """Intersect input audiences without turning separate input keys into alternatives."""
    scopes: set[ScopeRequirement] = set()
    markings: set[uuid.UUID] = set()
    for requirement in inputs:
        scopes.update(requirement.scopes)
        markings.update(requirement.markings)
    return AccessRequirements(frozenset(scopes), frozenset(markings))
