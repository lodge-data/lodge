"""Rule descriptions say whether an alternative needs every key or any one, and
name the record a relationship path reaches instead of spelling out the path."""

import uuid
from dataclasses import replace

from backend.modules.permissions.access_changes.language import (
    Names,
    _value,
    describe_rule,
    outline_rule,
    plural,
)
from backend.modules.permissions.data_access.rules import (
    AlternativeValues,
    ClassificationRule,
    GrantRule,
)

_DIMENSION = uuid.uuid4()
_ROLE = uuid.uuid4()
_NAMES = Names(
    vocabulary={_DIMENSION: "Athlete access"},
    types={"agreement": "agreement", "invoice": "invoice", "athlete_record": "athlete record"},
    roles={},
    groups={},
    people={},
    key_dimensions={},
    relationship_ends={
        "agreement_for_person": ("agreement", "person"),
        "invoice_for_athlete": ("invoice", "person"),
        "athlete_record_for": ("athlete_record", "person"),
    },
)


def _describe(match: str) -> str:
    values = AlternativeValues.model_validate(
        {
            "any_of": [
                {
                    "match": match,
                    "all_of": [
                        {"source": "record_id"},
                        {"source": "constant", "values": ["finance"]},
                    ],
                },
                {"all_of": [{"source": "constant", "values": ["everyone"]}]},
            ]
        }
    )
    return _value(values, _NAMES, "record")


def _to_athlete(first_hop: str) -> list[dict]:
    path = [
        {"domain": "entity", "relationship_type": first_hop, "direction": "outgoing"},
        {"domain": "entity", "relationship_type": "athlete_record_for", "direction": "incoming"},
    ]
    return [
        {"source": "related", "path": path, "value": {"source": "record_id"}},
        {
            "source": "related",
            "path": path,
            "value": {"source": "field", "path": ["properties", "vertical"]},
        },
    ]


def _contracts_rule(**overrides) -> ClassificationRule:
    definition = {
        "selector": {"asset_kinds": ["entity"], "entity_types": ["agreement", "invoice"]},
        "scopes": [
            {
                "dimension_id": str(_DIMENSION),
                "values": {
                    "source": "alternatives",
                    "any_of": [
                        {
                            "match": "any",
                            "all_of": _to_athlete("agreement_for_person")
                            + _to_athlete("invoice_for_athlete"),
                        },
                        {"all_of": [{"source": "constant", "values": ["finance"]}]},
                    ],
                },
            }
        ],
        "operations": ["read"],
    }
    definition.update(overrides)
    return ClassificationRule.model_validate(definition)


def test_an_all_alternative_joins_its_keys_with_and():
    assert _describe("all") == "the record's own key and 'finance' or 'everyone'"


def test_an_any_alternative_says_any_one_of_its_keys():
    assert _describe("any") == "any one of the record's own key or 'finance' or 'everyone'"


def test_paths_to_the_same_record_read_once_as_the_linked_record():
    description = describe_rule(_contracts_rule(), _NAMES)

    assert description == (
        "Only people who hold any one of the linked athlete record or the linked athlete "
        "record's vertical or 'finance' in Athlete access can open agreements and invoices."
    )


def test_an_any_rule_outlines_each_key_that_opens_it():
    outline = outline_rule(_contracts_rule(), _NAMES)

    assert outline == {
        "heading": "Agreements and invoices open to people who hold any one of these in "
        "Athlete access:",
        "items": [
            "the linked athlete record",
            "the linked athlete record's vertical",
            "'finance'",
        ],
    }


def test_a_rule_needing_keys_together_keeps_its_sentence():
    rule = _contracts_rule(
        scopes=[
            {
                "dimension_id": str(_DIMENSION),
                "values": {"source": "constant", "values": ["finance"]},
            },
            {
                "dimension_id": str(_DIMENSION),
                "values": {"source": "constant", "values": ["everyone"]},
            },
        ]
    )

    assert outline_rule(rule, _NAMES) is None


def test_an_unknown_relationship_still_names_its_path():
    names = Names(
        vocabulary=_NAMES.vocabulary,
        types=_NAMES.types,
        roles={},
        groups={},
        people={},
        key_dimensions={},
    )

    description = describe_rule(_contracts_rule(), names)

    assert "for every record that agreement for person, then is the target of" in description


def _catch_all_rule(conditions: list[dict], keys: list[str]) -> ClassificationRule:
    return ClassificationRule.model_validate(
        {
            "selector": {"asset_kinds": ["entity"], "conditions": conditions},
            "scopes": [
                {"dimension_id": str(_DIMENSION), "values": {"source": "constant", "values": keys}}
            ],
            "operations": ["read"],
        }
    )


def test_conditions_on_the_kind_of_record_are_named():
    rule = _catch_all_rule(
        [{"path": ["entity_type"], "operator": "not_in", "values": ["invoice", "agreement"]}],
        ["finance"],
    )

    assert describe_rule(rule, _NAMES) == (
        "Only people who hold 'finance' in Athlete access can open entities of every type "
        "except agreements and invoices."
    )


def test_conditions_on_a_property_are_named():
    rule = _catch_all_rule(
        [
            {"path": ["properties", "status"], "operator": "in", "values": ["open", "held"]},
            {"path": ["properties", "owner"], "operator": "exists"},
        ],
        ["finance"],
    )

    assert describe_rule(rule, _NAMES) == (
        "Only people who hold 'finance' in Athlete access can open entities whose status is "
        "'open' or 'held' and that have an owner."
    )


def test_a_rule_over_some_properties_names_them_not_the_record():
    rule = _catch_all_rule(
        [{"path": ["entity_type"], "operator": "equals", "values": ["invoice"]}], ["finance"]
    ).model_copy(update={"properties": frozenset({"unit_cost", "quoted_unit_price"})})

    assert describe_rule(rule, _NAMES) == (
        "Only people who hold 'finance' in Athlete access can see the quoted unit price and "
        "unit cost on entities that are invoices."
    )


def test_a_rule_opened_by_one_key_keeps_its_sentence():
    rule = _catch_all_rule(
        [{"path": ["entity_type"], "operator": "equals", "values": ["invoice"]}], ["finance"]
    )

    assert outline_rule(rule, _NAMES) is None


def test_an_older_preview_reads_in_todays_words():
    from backend.models.access.change_sets import AccessChangeSet
    from backend.modules.permissions.access_changes.reads import _reworded

    rule_id = uuid.uuid4()
    definition = {
        "kind": "classification",
        "selector": {
            "asset_kinds": ["entity"],
            "conditions": [{"path": ["entity_type"], "operator": "not_in", "values": ["invoice"]}],
        },
        "scopes": [
            {
                "dimension_id": str(_DIMENSION),
                "values": {"source": "constant", "values": ["finance"]},
            }
        ],
        "operations": ["read"],
    }
    row = AccessChangeSet(
        project_id=uuid.uuid4(),
        title="Close the rest",
        operations=[
            {"op": "create_rule", "id": str(rule_id), "name": "Rest", "definition": definition}
        ],
        requested_by_user_id=uuid.uuid4(),
        status="applied",
    )
    stored = {
        "id": str(rule_id),
        "name": "Rest",
        "change": "created",
        "description": "Only finance can open entities that match its conditions.",
        "outline": {"heading": "Entities that match its conditions:", "items": ["'finance'"]},
    }
    preview = {
        "status": "succeeded",
        "result": {
            "rules": [stored],
            "warnings": [{"code": "rule_matches_nothing", "message": "Matches nothing."}],
        },
    }

    reworded = _reworded(row, preview, lambda _: _NAMES)

    [rule] = reworded["result"]["rules"]
    assert rule["description"] == (
        "Only people who hold 'finance' in Athlete access can open entities of every type "
        "except invoices."
    )
    assert "outline" not in rule
    assert reworded["result"]["warnings"][0]["severity"] == "review"
    assert preview["result"]["rules"][0] is stored

    # A pending draft keeps its words: they name keys and kinds it has not created yet.
    row.status = "pending"
    assert _reworded(row, preview, lambda _: _NAMES)["result"]["rules"] == [stored]


def test_a_type_name_is_made_plural_on_its_head_noun():
    assert plural("Evaluation criterion (Acme shared sheets)") == (
        "Evaluation criteria (Acme shared sheets)"
    )
    assert plural("Person (Acme athletes master)") == "People (Acme athletes master)"
    assert plural("line item of invoice") == "line items of invoice"
    assert plural("Brand deal (Acme shared sheets)") == "Brand deals (Acme shared sheets)"
    assert plural("athlete record") == "athlete records"
    assert plural("Social account (Acme shared (old) sheets)") == (
        "Social accounts (Acme shared (old) sheets)"
    )


def _grant(selector: dict, values: list[str]) -> GrantRule:
    return GrantRule.model_validate(
        {
            "selector": selector,
            "scopes": [
                {
                    "dimension_id": str(_DIMENSION),
                    "values": {"source": "constant", "values": values},
                }
            ],
        }
    )


def test_a_grant_to_one_person_names_them_and_the_key():
    person = str(uuid.uuid4())
    names = replace(
        _NAMES,
        people={f"user:{person}": "Rosa Diaz"},
        key_values={(_DIMENSION, "fac-aus"): "Austin Assembly"},
    )
    rule = _grant(
        {"source": "direct", "principal_kind": "user", "principal_id": person}, ["FAC-AUS"]
    )

    assert describe_rule(rule, names) == "Rosa Diaz gets Austin Assembly in Athlete access."


def test_a_grant_to_a_role_keeps_the_plural_and_an_unknown_value_stays_quoted():
    names = replace(_NAMES, roles={_ROLE: "Editor"})
    rule = _grant({"source": "role", "selector_id": str(_ROLE)}, ["FAC-NEW"])

    assert describe_rule(rule, names) == (
        "People with the Editor role get 'FAC-NEW' in Athlete access."
    )


def test_a_case_sensitive_dimension_matches_the_value_as_written():
    names = replace(
        _NAMES,
        key_values={(_DIMENSION, "FAC-AUS"): "Austin Assembly"},
        case_sensitive={_DIMENSION: True},
    )
    rule = _grant({"source": "role", "selector_id": str(_ROLE)}, ["FAC-AUS"])

    assert describe_rule(rule, names) == (
        "People with the named role get Austin Assembly in Athlete access."
    )
