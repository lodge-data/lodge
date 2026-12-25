"""How the access picture explains a record nobody can open."""

from __future__ import annotations

import uuid

from backend.modules.permissions.access_changes.model import AccessModel, Group, Person
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement


def _model(acceptable: frozenset[uuid.UUID], held: uuid.UUID) -> AccessModel:
    model = AccessModel()
    model.groups["entity:airport"] = Group(
        "entity:airport", "entity", "airport", "airport", "airports"
    )
    dimension = uuid.uuid4()
    model.add_record(
        "r1",
        "JFK",
        "entity:airport",
        AccessRequirements(frozenset({ScopeRequirement(dimension, acceptable)})),
    )
    owner = Person("user", "owner", "Owner", keys={held: "because they manage the project"})
    model.people[owner.ref] = owner
    return model


def test_a_scope_that_found_no_value_is_explained_as_closed_to_everyone():
    model = _model(frozenset(), held=uuid.uuid4())

    can_open, reason = model.explain("user:owner", "r1")

    assert not can_open
    assert reason == "nobody can open this airport because a rule found no value on it"


def test_a_scope_with_keys_the_person_lacks_still_says_nothing_they_hold_opens_it():
    model = _model(frozenset({uuid.uuid4()}), held=uuid.uuid4())

    can_open, reason = model.explain("user:owner", "r1")

    assert not can_open
    assert reason == "nothing they hold opens this airport"


def test_a_reason_reads_after_because_without_repeating_it():
    held = uuid.uuid4()
    model = _model(frozenset({held}), held=held)

    can_open, reason = model.explain("user:owner", "r1")

    assert can_open
    assert reason == "they manage the project"
