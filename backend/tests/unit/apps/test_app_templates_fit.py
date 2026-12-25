"""Pure app template logic: suggestions, binding validation, rebinding, fit and naming."""

from __future__ import annotations

import uuid
from typing import Any

import pytest

from backend.modules.app_templates.bindings import InstallBindings, SocketChoice, resolve_bindings
from backend.modules.app_templates.errors import AppTemplateConflict, AppTemplateError
from backend.modules.app_templates.fit import missing_names, rebind
from backend.modules.app_templates.naming import free_name
from backend.modules.app_templates.sockets import (
    LinkShape,
    Ontology,
    TypeShape,
    suggest_entity,
    suggest_relationship,
)
from backend.modules.projects.definition_copy.readers import Asset


def shape(
    name: str,
    *,
    display: str | None = None,
    stratum: str = "operational",
    states: tuple[str, ...] = (),
    properties: tuple[str, ...] = (),
    aliases: tuple[str, ...] = (),
    parent: str | None = None,
) -> TypeShape:
    return TypeShape(
        uuid.uuid4(),
        name,
        display or name.title(),
        None,
        stratum,
        states,
        properties,
        aliases,
        parent,
    )


def link(name: str, from_type: str, to_type: str, *, display: str | None = None) -> LinkShape:
    return LinkShape(uuid.uuid4(), name, display or name.title(), None, from_type, to_type, (), ())


def ontology(types: list[TypeShape], links: list[LinkShape] | None = None) -> Ontology:
    entities = {item.name: item for item in types}
    relationships = {item.name: item for item in links or []}
    return Ontology(entities, relationships, set(entities), set(relationships))


TEMPLATE = ontology(
    [
        shape("deal", display="Deal", states=("open", "follow_up"), properties=("next_action",)),
        shape("touch", properties=("note",)),
    ],
    [link("deal_touch", "touch", "deal")],
)


def choose(
    entities: dict[str, dict[str, Any]], links: dict[str, dict[str, Any]]
) -> InstallBindings:
    return InstallBindings(
        entity_types={key: SocketChoice(**value) for key, value in entities.items()},
        relationship_types={key: SocketChoice(**value) for key, value in links.items()},
    )


# -- suggestions --------------------------------------------------------------


def test_suggestions_prefer_name_then_alias_then_display_name() -> None:
    socket = shape("deal", display="Deal")
    assert (
        suggest_entity(socket, ontology([shape("deal"), shape("x", aliases=("deal",))])) == "deal"
    )
    assert (
        suggest_entity(
            socket, ontology([shape("x", aliases=("deal",)), shape("y", display="DEAL")])
        )
        == "x"
    )
    assert suggest_entity(socket, ontology([shape("y", display="deal")])) == "y"
    assert suggest_entity(socket, ontology([shape("z")])) is None


def test_suggestions_skip_another_stratum() -> None:
    socket = shape("deal")
    assert suggest_entity(socket, ontology([shape("deal", stratum="world")])) is None


def test_relationship_suggestion_needs_accepting_endpoints() -> None:
    socket = link("deal_touch", "touch", "deal", display="Deal Touch")
    target = ontology(
        [shape("touch"), shape("deal")],
        [link("deal_touch", "deal", "touch"), link("x", "touch", "*", display="Deal Touch")],
    )
    suggestions = {"touch": "touch", "deal": "deal"}
    # Same name but reversed endpoints is passed over for the wildcard one.
    assert suggest_relationship(socket, target, suggestions) == "x"
    assert suggest_relationship(socket, target, {"touch": None, "deal": "deal"}) is None


# -- binding validation --------------------------------------------------------


def test_every_problem_is_named_at_once() -> None:
    target = ontology([shape("candidate"), shape("world_thing", stratum="world")], [])
    with pytest.raises(AppTemplateError) as refused:
        resolve_bindings(
            TEMPLATE,
            target,
            choose(
                {"deal": {"bind": "world_thing"}, "ghost": {"skip": True}},
                {"deal_touch": {"bind": "nope"}},
            ),
        )
    message = str(refused.value)
    assert "The template has no entity type 'ghost'." in message
    assert "Choose bind, add or skip for entity type 'touch'." in message
    assert "'deal' is operational and cannot bind to 'world_thing'" in message
    assert "the project has no active relationship type of that name" in message


def test_two_answers_for_one_socket_are_refused() -> None:
    with pytest.raises(AppTemplateError, match="exactly one of bind, add or skip"):
        resolve_bindings(
            TEMPLATE,
            ontology([]),
            choose(
                {"deal": {"add": True, "skip": True}, "touch": {"add": True}},
                {"deal_touch": {"add": True}},
            ),
        )


def test_add_refuses_a_taken_name_and_skipped_endpoints_force_a_skip() -> None:
    target = ontology([shape("touch")])
    target.taken_entity_names.add("deal")  # deprecated, still taken
    with pytest.raises(AppTemplateError) as refused:
        resolve_bindings(
            TEMPLATE,
            target,
            choose({"deal": {"add": True}, "touch": {"skip": True}}, {"deal_touch": {"add": True}}),
        )
    message = str(refused.value)
    assert "Entity type 'deal' cannot be added" in message
    assert "'touch' is skipped, so the relationship type must be skipped too" in message


def test_resolved_ontology_renames_added_endpoints() -> None:
    target = ontology([shape("candidate", states=("open",))])
    bound = resolve_bindings(
        TEMPLATE,
        target,
        choose(
            {"deal": {"bind": "candidate"}, "touch": {"add": True}}, {"deal_touch": {"add": True}}
        ),
    )
    added = bound.resolved.relationship_types["deal_touch"]
    assert (added.from_type, added.to_type) == ("touch", "candidate")
    assert bound.choices()["entity_types"] == {
        "deal": {"bind": "candidate"},
        "touch": {"add": True},
    }


# -- rebinding and fit ----------------------------------------------------------


def operation(**overrides: Any) -> Asset:
    payload = {
        "name": "log_touch",
        "target_entity_type": "deal",
        "allowed_source_states": ["open"],
        "resulting_state": "follow_up",
        "approval_policy": {"required_target_properties": ["next_action"]},
        "parameter_schema": {},
        "execution_adapter": "noop",
        "adapter_config": {},
        "effect_schema": {
            "effects": [
                {
                    "kind": "create_entity",
                    "entity_type": "touch",
                    "ref": "t",
                    "properties": {"note": {"parameter": "n"}},
                },
                {
                    "kind": "create_relationship",
                    "relationship_type": "deal_touch",
                    "from_ref": "created:t",
                    "to_ref": "target",
                },
                {
                    "kind": "update_entity",
                    "entity_ref": "linked:deal_touch",
                    "properties": {"note": {"target_property": "next_action"}},
                },
            ]
        },
        **overrides,
    }
    return Asset("operation type", uuid.uuid4(), payload["name"], payload)


def bound_to(target: Ontology, **choices: dict[str, Any]) -> Any:
    entities = {name: choices.get(name, {"add": True}) for name in ("deal", "touch")}
    return resolve_bindings(
        TEMPLATE, target, choose(entities, {"deal_touch": choices.get("deal_touch", {"add": True})})
    )


def test_rebinding_renames_every_type_name_and_linked_ref() -> None:
    target = ontology(
        [
            shape("candidate", states=("open", "follow_up"), properties=("next_action",)),
            shape("contact", properties=("note",)),
        ],
        [link("touches", "contact", "candidate")],
    )
    bindings = bound_to(
        target,
        deal={"bind": "candidate"},
        touch={"bind": "contact"},
        deal_touch={"bind": "touches"},
    )
    payload, walk = rebind(operation(), TEMPLATE, bindings)
    assert payload["target_entity_type"] == "candidate"
    create, relate, update = payload["effect_schema"]["effects"]
    assert create["entity_type"] == "contact"
    assert relate["relationship_type"] == "touches"
    assert update["entity_ref"] == "linked:touches"
    assert missing_names(walk, TEMPLATE, bindings) == []


def test_missing_states_and_properties_are_named_on_the_bound_type() -> None:
    target = ontology(
        [shape("candidate", states=("open",)), shape("contact")],
        [link("touches", "contact", "candidate")],
    )
    bindings = bound_to(
        target,
        deal={"bind": "candidate"},
        touch={"bind": "contact"},
        deal_touch={"bind": "touches"},
    )
    _, walk = rebind(operation(), TEMPLATE, bindings)
    assert missing_names(walk, TEMPLATE, bindings) == [
        "state follow_up on candidate",
        "property next_action on candidate",
        "property note on contact",
    ]


def test_a_property_the_template_does_not_declare_is_not_checked() -> None:
    target = ontology(
        [shape("candidate", states=("open", "follow_up"), properties=("next_action",))]
    )
    bindings = bound_to(target, deal={"bind": "candidate"})
    _, walk = rebind(
        operation(
            effect_schema={
                "effects": [
                    {"kind": "update_target_properties", "properties": {"canonical_name": "x"}}
                ]
            }
        ),
        TEMPLATE,
        bindings,
    )
    assert missing_names(walk, TEMPLATE, bindings) == []


def test_opaque_content_fits_only_with_identity_bindings() -> None:
    prose = Asset(
        "agent task",
        uuid.uuid4(),
        "summarize",
        {"name": "summarize", "goal_prompt": "Summarize each deal."},
    )
    added = bound_to(ontology([]))
    _, walk = rebind(prose, TEMPLATE, added)
    assert missing_names(walk, TEMPLATE, added) == []

    renamed = bound_to(ontology([shape("candidate")]), deal={"bind": "candidate"})
    _, walk = rebind(prose, TEMPLATE, renamed)
    assert missing_names(walk, TEMPLATE, renamed) == [
        "entity type deal, named directly in content that cannot be rebound, is bound to candidate"
    ]
    # Whole identifiers only: "dealer" does not name the deal socket.
    word = Asset("agent task", uuid.uuid4(), "x", {"name": "x", "goal_prompt": "Ask the dealer."})
    _, walk = rebind(word, TEMPLATE, renamed)
    assert missing_names(walk, TEMPLATE, renamed) == []


# -- naming ---------------------------------------------------------------------


def test_free_name_takes_the_lowest_free_suffix_and_reserves_it() -> None:
    taken = {"log_touch", "log_touch_2", "log_touch_4"}
    assert free_name("log_touch", taken, kind="operation type", limit=64) == "log_touch_3"
    assert free_name("log_touch", taken, kind="operation type", limit=64) == "log_touch_5"
    assert "log_touch_3" in taken
    assert free_name("fresh", taken, kind="operation type", limit=64) == "fresh"
    assert "fresh" in taken


def test_a_suffix_past_the_limit_is_refused_not_truncated() -> None:
    name = "x" * 63
    with pytest.raises(AppTemplateConflict, match="longer than the 64-character limit"):
        free_name(name, {name}, kind="operation type", limit=64)
