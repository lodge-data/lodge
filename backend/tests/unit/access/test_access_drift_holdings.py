"""What opens a drifted record and what the persona has toward it, in words.

Adrian manages athletes; Viewers and Editors see every
athlete; a sync dropped the rows that linked Adrian to Corin Walden and
Tycho Frost, whose records now open only to everyone with all-athlete access.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from backend.modules.permissions.access_changes.language import Names
from backend.modules.permissions.access_changes.model import Person
from backend.modules.permissions.data_access.rule_store import StoredRule
from backend.modules.permissions.data_access.rules import (
    ConstantValues,
    FieldValues,
    GrantRule,
    GrantScope,
    PrincipalSelector,
    RecordIdentity,
    RelatedValues,
    RelationshipStep,
)
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.modules.permissions.view_as import drift_holdings
from backend.modules.permissions.view_as.drift_holdings import Wording

PROJECT = uuid.uuid4()
ATHLETE = uuid.uuid4()  # the "athlete" dimension
EVERYONE = uuid.uuid4()  # the key every unmanaged athlete gets
VIEWER, EDITOR, PARTNERS = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
NOW = datetime(2026, 12, 16, tzinfo=UTC)

ATHLETES = ["Corin Walden", "Tycho Frost", "Tamsin Marsh", "Bastian Crewe"]
KEYS = {name: uuid.uuid4() for name in ATHLETES}
RECORDS = {name: uuid.uuid4() for name in ATHLETES}
DUPLICATE_KEY, DUPLICATE = uuid.uuid4(), uuid.uuid4()  # a second "Corin Walden" record


def _stored(name: str, rule: GrantRule) -> StoredRule:
    return StoredRule(
        id=uuid.uuid4(),
        project_id=PROJECT,
        kind="grant",
        name=name,
        enabled=True,
        rule=rule,
        managed_for=None,
        version=1,
        created_by=None,
        updated_by=None,
        created_at=NOW,
        updated_at=NOW,
    )


def _every_athlete(role: uuid.UUID) -> StoredRule:
    return _stored(
        "Staff see every athlete",
        GrantRule(
            selector=PrincipalSelector(source="role", selector_id=role),
            scopes=(GrantScope(dimension_id=ATHLETE, whole_dimension=True),),
        ),
    )


MANAGERS = _stored(
    "Managers see their athletes",
    GrantRule(
        selector=PrincipalSelector(source="linked_entity"),
        scopes=(
            GrantScope(
                dimension_id=ATHLETE,
                values=RelatedValues(
                    path=(RelationshipStep(relationship_type="manages", direction="outgoing"),),
                    value=RecordIdentity(),
                ),
            ),
        ),
    ),
)


def _names() -> Names:
    vocabulary = {ATHLETE: "athlete", EVERYONE: "Everyone"}
    vocabulary.update({KEYS[name]: f"{name} (athlete)" for name in ATHLETES})
    vocabulary[DUPLICATE_KEY] = "Corin Walden (athlete)"
    return Names(
        vocabulary=vocabulary,
        types={},
        roles={VIEWER: "Viewer", EDITOR: "Editor", PARTNERS: "Front Desk"},
        groups={},
        people={},
        key_dimensions={key: ATHLETE for key in [EVERYONE, DUPLICATE_KEY, *KEYS.values()]},
    )


def _wording(*rules: StoredRule) -> Wording:
    rules = rules or (MANAGERS, _every_athlete(VIEWER), _every_athlete(EDITOR))
    key_records = {KEYS[name]: RECORDS[name] for name in ATHLETES}
    key_records[DUPLICATE_KEY] = DUPLICATE
    record_names = {RECORDS[name]: name for name in ATHLETES}
    record_names[DUPLICATE] = "Corin Walden"
    names = _names()
    return Wording(
        names=names,
        rules=tuple(rules),
        verbs=drift_holdings.grant_verbs(rules, names),
        key_records=key_records,
        key_values={EVERYONE: "everyone"},
        record_names=record_names,
    )


def _needs(name: str) -> AccessRequirements:
    """What an unmanaged athlete's record asks for now: its manager, or everyone's key."""
    return AccessRequirements(
        scopes=frozenset(
            [
                ScopeRequirement(
                    dimension_id=ATHLETE, acceptable_keys=frozenset([KEYS[name], EVERYONE])
                )
            ]
        )
    )


def _adrian(*keys: uuid.UUID) -> Person:
    return Person(
        kind="user",
        principal_id="adrian",
        name="Adrian (Manager)",
        keys={key: "because Adrian manages this {record}" for key in keys},
    )


def test_each_way_to_open_it_is_its_own_line_never_a_key_name():
    required = drift_holdings.requires(_needs("Tycho Frost"), _wording())

    assert required == [
        {
            "dimension": "athlete",
            "any_of": [
                {"kind": "relation", "text": "People who manage Tycho Frost"},
                {"kind": "all", "text": "All-athlete access (Editor and Viewer)"},
            ],
        }
    ]


def test_options_read_as_roles_a_sheet_match_and_all_access():
    """An "everyone" key: given by name to three roles, by a rule that matches
    people's details, and with every key to admin-level roles."""
    by_role = [
        _stored(
            f"{name} see all athletes",
            GrantRule(
                selector=PrincipalSelector(source="role", selector_id=role),
                scopes=(
                    GrantScope(dimension_id=ATHLETE, values=ConstantValues(values=("everyone",))),
                ),
            ),
        )
        for name, role in (("Viewers", VIEWER), ("Editors", EDITOR), ("Partners", PARTNERS))
    ]
    tier = _stored(
        "Access tier from the Staff Access sheet",
        GrantRule(
            selector=PrincipalSelector(source="linked_entity"),
            scopes=(
                GrantScope(
                    dimension_id=ATHLETE,
                    values=RelatedValues(
                        path=(
                            RelationshipStep(relationship_type="has_tier", direction="outgoing"),
                        ),
                        value=FieldValues(path=("properties", "tier")),
                    ),
                ),
            ),
        ),
    )
    admins = _stored(
        "Admins see every athlete",
        GrantRule(
            selector=PrincipalSelector(
                source="capability", required_capability="project.member.manage"
            ),
            scopes=(GrantScope(dimension_id=ATHLETE, whole_dimension=True),),
        ),
    )
    wording = _named_access(_wording(MANAGERS, *by_role, tier, admins))

    assert drift_holdings.options(EVERYONE, wording) == [
        {"kind": "role", "text": "Editor, Front Desk or Viewer role"},
        {
            "kind": "match",
            "text": 'A match for the rule "Access tier from the Staff Access sheet"',
        },
        {"kind": "all", "text": "All Athlete access (admin-level roles)"},
    ]
    everyone_only = AccessRequirements(
        scopes=frozenset(
            [ScopeRequirement(dimension_id=ATHLETE, acceptable_keys=frozenset([EVERYONE]))]
        )
    )
    held = drift_holdings.holds(_adrian(KEYS["Tamsin Marsh"]), everyone_only, wording)
    assert held["lines"] == [{"kind": "miss", "text": "Has none of these", "record_id": None}]


def test_a_key_no_rule_gives_says_nobody_holds_it():
    assert drift_holdings.options(EVERYONE, _wording(MANAGERS)) == [
        {"kind": "none", "text": "Nobody yet: no grant rule gives this athlete access"}
    ]


def test_a_dimension_named_as_access_is_not_said_twice():
    held = drift_holdings.holds(_adrian(), _needs("Tycho Frost"), _named_access(_wording()))

    assert drift_holdings.options(EVERYONE, _named_access(_wording())) == [
        {"kind": "all", "text": "All Athlete access (Editor and Viewer)"}
    ]
    assert [line["text"] for line in held["lines"]] == [
        "Doesn't manage Tycho Frost",
        "Has none of the other options",
    ]


def _named_access(wording: Wording) -> Wording:
    """The same project with the dimension named "Athlete access"."""
    names = wording.names
    return Wording(
        names=Names(
            vocabulary={**names.vocabulary, ATHLETE: "Athlete access"},
            types={},
            roles=names.roles,
            groups={},
            people={},
            key_dimensions=names.key_dimensions,
        ),
        rules=wording.rules,
        verbs=drift_holdings.grant_verbs(wording.rules, names),
        key_records=wording.key_records,
        key_values=wording.key_values,
        record_names=wording.record_names,
    )


def test_the_persona_has_what_they_manage_then_the_gap():
    adrian = _adrian(KEYS["Tamsin Marsh"], KEYS["Bastian Crewe"])

    held = drift_holdings.holds(adrian, _needs("Tycho Frost"), _wording())

    assert held == {
        "held": [{"verb": "manages", "names": ["Bastian Crewe", "Tamsin Marsh"], "more": 0}],
        "lines": [
            {"kind": "miss", "text": "Doesn't manage Tycho Frost", "record_id": None},
            {"kind": "miss", "text": "Has none of the other options", "record_id": None},
        ],
    }


def test_a_same_named_duplicate_is_said_once_with_the_record_to_open():
    adrian = _adrian(KEYS["Tamsin Marsh"], DUPLICATE_KEY)

    held = drift_holdings.holds(adrian, _needs("Corin Walden"), _wording())

    assert held["held"] == [{"verb": "manages", "names": ["Tamsin Marsh"], "more": 0}]
    assert held["lines"][-1] == {
        "kind": "duplicate",
        "text": 'Manages a different "Corin Walden" record (possible duplicate)',
        "record_id": str(DUPLICATE),
    }
    assert sum("Corin Walden" in line["text"] for line in held["lines"]) == 2


def test_nothing_held_reads_as_nothing_and_long_lists_are_capped():
    nothing = drift_holdings.holds(_adrian(), _needs("Tycho Frost"), _wording())
    many = drift_holdings.holds(
        _adrian(*(KEYS[name] for name in ATHLETES if name != "Tycho Frost"), DUPLICATE_KEY),
        _needs("Tycho Frost"),
        _wording(),
    )

    assert nothing["held"] == [{"verb": "manages", "names": [], "more": 0}]
    assert many["held"] == [
        {
            "verb": "manages",
            "names": ["Bastian Crewe", "Corin Walden", "Corin Walden"],
            "more": 1,
        }
    ]


def test_what_opens_it_is_said_as_such():
    adrian = _adrian(KEYS["Tycho Frost"])

    held = drift_holdings.holds(adrian, _needs("Tycho Frost"), _wording())

    assert held["lines"] == [{"kind": "opens", "text": "Manages Tycho Frost", "record_id": None}]


def test_an_open_record_and_a_record_no_rule_value_opens_are_said_plainly():
    nobody = AccessRequirements(
        scopes=frozenset([ScopeRequirement(dimension_id=ATHLETE, acceptable_keys=frozenset())])
    )

    assert drift_holdings.requires(None, _wording())[0]["any_of"] == [
        {"kind": "open", "text": "Anyone who can open the project"}
    ]
    assert drift_holdings.requires(nobody, _wording())[0]["any_of"] == [
        {"kind": "none", "text": "Nobody: a rule found no value on this record"}
    ]
    assert drift_holdings.holds(_adrian(), None, _wording()) == {"held": [], "lines": []}
