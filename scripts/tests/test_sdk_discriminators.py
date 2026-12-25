"""The pinned template restriction follows declarations, never endpoint names."""

import copy
import json
import subprocess
import sys
from pathlib import Path

import pytest

from backend.api.admin_entity.resolution_serialization import (
    DecisionAcceptRead,
    DecisionSpecializationRead,
    EntityResolutionDecisionRead,
)
from scripts.check_sdk_discriminators import (
    check_discriminators,
    discriminator_context,
    nullable_object_alias_titles,
)
from scripts.tests.sdk_review_fixture import review_fixture

ROOT = Path(__file__).resolve().parents[2]


def test_actual_public_and_full_review_fixture_are_closed_discriminator_unions():
    assert check_discriminators(json.loads((ROOT / "docs/public-openapi.json").read_text())) == 3
    assert check_discriminators(review_fixture()) == 3
    _, shapes = discriminator_context(review_fixture())
    nullable_uuid = shapes["RejectedResolutionReview"]["candidate_entity_id"]
    assert nullable_uuid == {"types": ["null", "string"], "nullable": True, "required": True}


def test_open_union_stops_the_actual_codegen_preflight_command(tmp_path):
    fixture = review_fixture()
    fixture["components"]["schemas"]["CommittedResolutionReview"]["additionalProperties"] = True
    path = tmp_path / "open-union.json"
    path.write_text(json.dumps(fixture))
    result = subprocess.run(
        [sys.executable, str(ROOT / "scripts/check_sdk_discriminators.py"), str(path)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 1 and "additionalProperties:false" in result.stderr


@pytest.mark.parametrize("additional", [True, None, {"type": "string"}])
def test_open_discriminator_mapping_fails_codegen_preflight(additional):
    fixture = review_fixture()
    fixture["components"]["schemas"]["CommittedResolutionReview"]["additionalProperties"] = (
        additional
    )
    with pytest.raises(ValueError, match="additionalProperties:false"):
        check_discriminators(fixture)


def test_alias_or_missing_literal_mapping_fails_codegen_preflight():
    fixture = review_fixture()
    schema = fixture["paths"]["/proof/accept"]["post"]["responses"]["200"]["content"][
        "application/json"
    ]["schema"]
    schema["discriminator"]["mapping"]["unknown"] = schema["discriminator"]["mapping"].pop(
        "committed_action"
    )
    with pytest.raises(ValueError, match="literal tags"):
        check_discriminators(fixture)


@pytest.mark.parametrize(
    "action,old_model",
    [
        ("accept", DecisionAcceptRead),
        ("reject", EntityResolutionDecisionRead),
        ("specialize", DecisionSpecializationRead),
    ],
)
def test_additive_normal_tag_preserves_old_consumer_fields(action, old_model):
    wire = json.loads((Path(__file__).parent / "fixtures/resolution-review-wire.json").read_text())
    payload = wire[action]
    old = old_model.model_validate(payload).model_dump(mode="json")
    without_tag = copy.deepcopy(payload)
    del without_tag["type"]
    assert old == old_model.model_validate(without_tag).model_dump(mode="json")


def test_only_unambiguous_canonical_free_object_nullable_titles_are_retained():
    nullable = {
        "title": "Opaque data",
        "anyOf": [{"type": "object", "additionalProperties": True}, {"type": "null"}],
    }
    spec = {
        "fields": [
            nullable,
            {"title": "Opaque data", "type": "object", "additionalProperties": True},
        ]
    }
    assert nullable_object_alias_titles(spec) == ["Opaque data"]
    spec["fields"].append({"title": "Opaque data", "type": "string"})
    assert nullable_object_alias_titles(spec) == []


@pytest.mark.parametrize(
    "object_schema",
    [
        {"type": "object", "additionalProperties": False},
        {"type": "object", "additionalProperties": True, "properties": {"id": {"type": "string"}}},
        {"type": "array", "items": {"type": "string"}},
        {"$ref": "#/components/schemas/NamedObject"},
        {
            "type": "object",
            "additionalProperties": True,
            "$ref": "#/components/schemas/NamedObject",
        },
        {
            "type": "object",
            "additionalProperties": True,
            "allOf": [{"$ref": "#/components/schemas/NamedObject"}],
        },
        {"type": "object", "additionalProperties": True, "const": {"id": "fixed"}},
        {"anyOf": None},
    ],
)
def test_closed_structured_array_and_reference_titles_are_not_free_object_aliases(object_schema):
    assert (
        nullable_object_alias_titles(
            {"title": "Typed data", "anyOf": [object_schema, {"type": "null"}]}
        )
        == []
    )


def test_actual_public_histories_alias_retains_its_canonical_object_null_type():
    assert "Histories" in nullable_object_alias_titles(
        json.loads((ROOT / "docs/public-openapi.json").read_text())
    )


@pytest.mark.parametrize(
    "sibling", [{"$ref": "#/components/schemas/NamedObject"}, {"allOf": [{"type": "object"}]}]
)
def test_nullable_alias_with_structured_siblings_is_not_reinterpreted(sibling):
    assert (
        nullable_object_alias_titles(
            {
                "title": "Opaque data",
                "anyOf": [{"type": "object", "additionalProperties": True}, {"type": "null"}],
                **sibling,
            }
        )
        == []
    )
