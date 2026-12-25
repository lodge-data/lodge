"""Scope combination and benchmark inputs must never widen ordinary visibility."""

import uuid

from backend.modules.permissions.data_access.tuples import (
    AccessRequirements,
    PrincipalGrants,
    ScopeRequirement,
    combine_requirements,
)


def test_alternatives_within_one_dimension_and_conjunction_across_dimensions() -> None:
    department, site = uuid.uuid4(), uuid.uuid4()
    quality, assembly, toledo, detroit = (uuid.uuid4() for _ in range(4))
    requirement = AccessRequirements(
        frozenset(
            {
                ScopeRequirement(department, frozenset({quality, assembly})),
                ScopeRequirement(site, frozenset({toledo})),
            }
        )
    )
    assert PrincipalGrants(keys=frozenset({quality, toledo})).permits(requirement)
    assert PrincipalGrants(keys=frozenset({assembly, toledo})).permits(requirement)
    assert not PrincipalGrants(keys=frozenset({quality, detroit})).permits(requirement)
    assert not PrincipalGrants(keys=frozenset({quality})).permits(requirement)


def test_combining_two_athletes_requires_both_even_in_the_same_dimension() -> None:
    athlete, first, second = (uuid.uuid4() for _ in range(3))
    inputs = [
        AccessRequirements(frozenset({ScopeRequirement(athlete, frozenset({key}))}))
        for key in (first, second)
    ]
    combined = combine_requirements(inputs)
    assert not PrincipalGrants(keys=frozenset({first})).permits(combined)
    assert not PrincipalGrants(keys=frozenset({second})).permits(combined)
    assert PrincipalGrants(keys=frozenset({first, second})).permits(combined)
    assert PrincipalGrants(dimensions=frozenset({athlete})).permits(combined)


def test_every_marking_is_required_and_scope_grants_do_not_grant_clearance() -> None:
    first, second = uuid.uuid4(), uuid.uuid4()
    requirement = AccessRequirements(markings=frozenset({first, second}))
    assert not PrincipalGrants(keys=frozenset({first, second})).permits(requirement)
    assert not PrincipalGrants(clearances=frozenset({first})).permits(requirement)
    assert PrincipalGrants(clearances=frozenset({first, second})).permits(requirement)


def test_an_unresolved_scope_is_closed_even_to_a_whole_dimension_grant() -> None:
    dimension = uuid.uuid4()
    requirement = AccessRequirements(frozenset({ScopeRequirement(dimension, frozenset())}))
    assert not requirement.is_open
    assert not PrincipalGrants(dimensions=frozenset({dimension})).permits(requirement)


def test_combination_is_canonical_and_open_inputs_do_not_remove_restrictions() -> None:
    dimension, key, marking = (uuid.uuid4() for _ in range(3))
    scoped = AccessRequirements(frozenset({ScopeRequirement(dimension, frozenset({key}))}))
    marked = AccessRequirements(markings=frozenset({marking}))
    first = combine_requirements([scoped, marked, AccessRequirements(), scoped])
    second = combine_requirements([marked, scoped])
    assert first == second
    assert first.canonical() == second.canonical()
    assert PrincipalGrants().permits(AccessRequirements())
    assert not PrincipalGrants().permits(first)
