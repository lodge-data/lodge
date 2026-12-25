"""The profile serializer must not hand out an unfiltered profile by omission.

``entity_profile_to_public_dict`` keys everything off ``properties``: with ``None``
it returns the persisted copy of the property values raw, leaves the generated
summary unredacted, and passes the claim groups through unfiltered even though each
one carries its property's current value.

That was the DEFAULT, so a caller who simply did not pass the argument got the whole
profile. This pins the two halves of the fix: the argument is required, so an
omission is a type error rather than a silent bypass, and a caller holding nothing
gets nothing.
"""

from __future__ import annotations

import ast
import inspect
import uuid
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit


def test_properties_has_no_default_on_either_entry_point() -> None:
    """A default of None is the fail-open path; a wrapper with one reopens it.

    Checked on the signature rather than by calling, because the failure being
    prevented is a caller that never passes the argument at all -- which a
    behavioural test cannot express once the default is gone.
    """
    from backend.modules.ontology.entity_profiles import serialization, service

    for module in (serialization, service):
        signature = inspect.signature(module.entity_profile_to_public_dict)
        parameter = signature.parameters["properties"]
        assert parameter.default is inspect.Parameter.empty, (
            f"{module.__name__}.entity_profile_to_public_dict gives `properties` a "
            "default, so a caller that omits it silently receives the unredacted "
            "profile: raw property values, an unredacted summary, and unfiltered "
            "claim groups."
        )
        assert parameter.kind is inspect.Parameter.KEYWORD_ONLY


def test_a_withheld_property_takes_its_claims_and_the_summary_with_it() -> None:
    """A filtered view drops the field, its claim group, and the summary quoting it.

    The generated summary may recite any property, so withholding one blanks it;
    the claim group of the withheld property is dropped, never served with its
    current value.
    """
    from backend.models.knowledge.entity_profiles import EntityProfile
    from backend.modules.ontology.entity_profiles.serialization import (
        entity_profile_to_public_dict,
    )

    profile = EntityProfile(
        entity_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        display_name="Acme",
        summary="Acme's SSN is 123-45-6789.",
        profile_properties={"name": "Acme", "ssn": "123-45-6789"},
        claim_groups=[
            {"property_name": "name", "current_value": "Acme"},
            {"property_name": "ssn", "current_value": "123-45-6789"},
        ],
    )

    payload = entity_profile_to_public_dict(
        profile, properties={"name": "Acme"}, withheld=frozenset({"ssn"})
    )

    assert payload["properties"] == {"name": "Acme"}
    assert payload["summary"] == ""
    assert [group["property_name"] for group in payload["claim_groups"]] == ["name"]
    assert "123-45-6789" not in repr(payload)

    unfiltered = entity_profile_to_public_dict(profile, properties={"name": "Acme"})
    assert unfiltered["summary"] == profile.summary, "nothing withheld keeps the summary"


def test_the_ingest_tool_does_not_serialize_a_profile_unfiltered() -> None:
    """The one caller that had no principal states its filtered property set.

    Asserted on the source rather than by driving the whole tabular agent: the
    property that matters is that this call site passes a FILTERED set, and an
    end-to-end run would need an embedder, a datatable and an LLM to reach it.
    """
    source = (
        Path(__file__).resolve().parents[4] / "backend/core/ontology/registry/resolution_tools.py"
    ).read_text()
    calls = [
        node
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "entity_profile_to_public_dict"
    ]
    assert len(calls) == 1
    assert {keyword.arg: ast.unparse(keyword.value) for keyword in calls[0].keywords} == {
        "properties": "visible_properties",
        "withheld": "refused",
    }
