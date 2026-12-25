"""A summary-only change cannot justify accepting different timeline inputs."""

import hashlib
import json

import pytest

from backend.modules.ontology.tabular_mapping.materialization.time_series_contract import (
    definition_fingerprint,
    equivalent_value_definitions,
)


def property_definition(**overrides):
    return {
        "property": "quantity",
        "timestamp_column": "recorded_at",
        "value_column": "units",
        "value_type": "number",
        "shadow": "mean",
        **overrides,
    }


def equivalent(previous, current, **overrides):
    arguments = {
        "previous_fingerprint": definition_fingerprint(previous),
        "current_fingerprint": definition_fingerprint(current),
        **overrides,
    }
    return equivalent_value_definitions(previous, current, **arguments)


def test_summary_change_preserves_values_but_not_full_definition_identity():
    previous = [property_definition()]
    current = [property_definition(shadow="sum")]
    assert definition_fingerprint(previous) != definition_fingerprint(current)
    assert equivalent(previous, current)


@pytest.mark.parametrize(
    "change",
    [
        {"property": "total"},
        {"timestamp_column": "received_at"},
        {"value_column": "adjusted_units"},
        {"value_type": "string"},
    ],
)
def test_changed_timeline_input_is_not_equivalent(change):
    assert not equivalent([property_definition()], [property_definition(**change)])


def test_untrusted_or_ambiguous_retained_definitions_fail_closed():
    properties = [property_definition()]
    assert not equivalent(properties, properties, previous_fingerprint="wrong")
    assert not equivalent(properties, properties, current_fingerprint="wrong")
    assert not equivalent(properties * 2, properties * 2)
    assert not equivalent([], [])
    assert not equivalent(properties, properties + [property_definition(property="other")])
    assert not equivalent_value_definitions(
        [{}], properties, previous_fingerprint="wrong", current_fingerprint="wrong"
    )


def test_existing_fingerprint_encoding_is_unchanged():
    previous_payload = json.dumps(
        (("quantity", "recorded_at", "units", "number", "mean"),),
        separators=(",", ":"),
    )
    assert (
        definition_fingerprint([property_definition()])
        == hashlib.sha256(previous_payload.encode("utf-8")).hexdigest()
    )
