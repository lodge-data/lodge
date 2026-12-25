from __future__ import annotations

import uuid

import pytest

from backend.core.agent.entity_source_tools import (
    AttachEntitySourcesTool,
    ExtractEntitySourceFactsTool,
)

pytestmark = pytest.mark.unit


def test_attach_entity_sources_schema_supports_one_call_extraction() -> None:
    tool = AttachEntitySourcesTool(lambda: None, uuid.uuid4(), uuid.uuid4())

    schema = tool.schema()

    assert schema["name"] == "attach_entity_sources"
    assert schema["parameters"]["properties"]["assignments"]["maxItems"] == 1000
    assert "extract_facts" in schema["parameters"]["properties"]
    assert "do not copy page text" in schema["description"]


def test_extract_entity_source_facts_is_a_governed_mutation() -> None:
    tool = ExtractEntitySourceFactsTool(lambda: None, uuid.uuid4(), uuid.uuid4())

    assert tool.mutation_kind({}) == "ontology_write"
    preview = tool.preview({"source_link_ids": [str(uuid.uuid4()), str(uuid.uuid4())]})
    assert preview.summary == "Queue fact extraction from 2 entity source links"
    assert preview.reversible is False
