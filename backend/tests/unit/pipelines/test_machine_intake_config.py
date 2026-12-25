"""Mapping documents are validated when written, not discovered when a message arrives."""

from __future__ import annotations

import copy

import pytest
from pydantic import ValidationError

from backend.modules.machine_intake.config import parse_mapping, template_tokens
from backend.modules.machine_intake.profiles import machine_cell_profile
from backend.modules.machine_intake.topics import filter_matches, subscription_filters, valid_filter

pytestmark = pytest.mark.unit


def _profile() -> dict:
    return copy.deepcopy(machine_cell_profile())


def test_the_default_profile_is_a_valid_mapping() -> None:
    mapping = parse_mapping(_profile())

    assert [stream.name for stream in mapping.streams] == [
        "machines",
        "work_orders",
        "inspections",
        "parts",
        "locations",
        "operators",
        "agent_decisions",
    ]


def test_two_streams_may_not_describe_one_entity_type() -> None:
    raw = _profile()
    raw["streams"][1]["entity_type"] = "machine"

    with pytest.raises(ValidationError, match="only one stream"):
        parse_mapping(raw)


def test_a_relationship_must_target_a_stream_that_exists() -> None:
    raw = _profile()
    raw["streams"][0]["relationships"][0]["target_stream"] = "ghosts"

    with pytest.raises(ValidationError, match="unknown stream"):
        parse_mapping(raw)


def test_a_relationship_target_needs_a_single_token_identity() -> None:
    raw = _profile()
    raw["streams"][2]["relationships"][0]["target_stream"] = "inspections"
    raw["streams"][2]["relationships"][0]["field"] = "work_order"

    with pytest.raises(ValidationError, match="single-token identity"):
        parse_mapping(raw)


@pytest.mark.parametrize("column", ["entity_key", "observed_at", "Bad Name", "1st"])
def test_a_field_cannot_take_a_reserved_or_malformed_column_name(column: str) -> None:
    raw = _profile()
    raw["streams"][0]["fields"][0]["column"] = column

    with pytest.raises(ValidationError):
        parse_mapping(raw)


def test_a_state_map_may_only_target_declared_states() -> None:
    raw = _profile()
    raw["streams"][0]["state"]["map"]["RUN"] = "flying"

    with pytest.raises(ValidationError, match="undeclared states"):
        parse_mapping(raw)


def test_a_field_source_needs_a_known_prefix() -> None:
    raw = _profile()
    raw["streams"][0]["fields"][0]["sources"] = ["register:40001"]

    with pytest.raises(ValidationError, match="metric:, json: or ctx:"):
        parse_mapping(raw)


@pytest.mark.parametrize("template", ["{device.name}", "{device!r}", "{device:>8}", "{0}", "{"])
def test_identity_templates_allow_only_plain_tokens(template: str) -> None:
    with pytest.raises(ValueError):
        template_tokens(template)


def test_unknown_keys_are_refused_so_typos_do_not_silently_do_nothing() -> None:
    raw = _profile()
    raw["streams"][0]["selector"] = raw["streams"][0].pop("selectors")

    with pytest.raises(ValidationError):
        parse_mapping(raw)


def test_a_json_selector_needs_a_topic() -> None:
    raw = _profile()
    raw["streams"][1]["selectors"] = [{"kind": "json"}]

    with pytest.raises(ValidationError, match="topic filter"):
        parse_mapping(raw)


@pytest.mark.parametrize(
    ("topic_filter", "topic", "expected"),
    [
        ("a/+/c", "a/b/c", True),
        ("a/+/c", "a/b/d", False),
        ("a/#", "a/b/c/d", True),
        ("a/#", "a", True),
        ("#", "anything/at/all", True),
        ("a/b", "a/b/c", False),
        ("a/b/c", "a/b", False),
        ("+/+/+/mes/#", "plant/site/cell/mes/work_order.released", True),
        ("+/+/+/mes/#", "plant/site/mes/work_order.released", False),
    ],
)
def test_topic_filters_follow_mqtt_wildcard_rules(
    topic_filter: str, topic: str, expected: bool
) -> None:
    assert filter_matches(topic_filter, topic) is expected


@pytest.mark.parametrize("bad", ["", "a/#/b", "a/b#", "a+/b", "x\0y"])
def test_malformed_topic_filters_are_refused(bad: str) -> None:
    assert not valid_filter(bad)


def test_subscriptions_cover_every_selector_without_duplicates() -> None:
    mapping = parse_mapping(_profile())

    assert subscription_filters(mapping) == ["spBv1.0/#", "+/+/+/mes/#"]


def test_allowed_groups_narrow_the_sparkplug_subscription() -> None:
    raw = _profile()
    raw["allowed_groups"] = ["plant-a", "plant-b"]

    filters = subscription_filters(parse_mapping(raw), ["vendor/+/alarms"])

    assert filters == ["spBv1.0/plant-a/#", "spBv1.0/plant-b/#", "+/+/+/mes/#", "vendor/+/alarms"]


def test_a_relationship_may_fall_back_across_streams_but_not_repeat_one() -> None:
    raw = _profile()
    parts = next(s for s in raw["streams"] if s["name"] == "parts")
    parts["relationships"][1]["fallback_streams"] = ["machines"]

    with pytest.raises(ValidationError, match="only once"):
        parse_mapping(raw)


def test_a_fallback_stream_must_exist_and_have_a_single_token_identity() -> None:
    raw = _profile()
    parts = next(s for s in raw["streams"] if s["name"] == "parts")
    parts["relationships"][1]["fallback_streams"] = ["ghosts"]
    with pytest.raises(ValidationError, match="unknown stream"):
        parse_mapping(raw)

    parts["relationships"][1]["fallback_streams"] = ["inspections"]
    with pytest.raises(ValidationError, match="single-token identity"):
        parse_mapping(raw)


def test_a_stream_may_defer_only_to_another_existing_stream() -> None:
    raw = _profile()
    locations = next(s for s in raw["streams"] if s["name"] == "locations")
    for bad in ("ghosts", "locations"):
        locations["defer_identity_to"] = [bad]
        with pytest.raises(ValidationError, match="defers to unknown stream"):
            parse_mapping(raw)
