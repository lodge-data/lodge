"""A selected custom ontology reaches every extraction call and graph writes."""

from __future__ import annotations

import asyncio
import json
import uuid
from types import SimpleNamespace

import pytest
from sqlmodel import select

from backend.core.ontology.extraction.single_pass import resolve_single_pass_document
from backend.core.ontology.extraction.type_scope import extraction_type_scope
from backend.models.documents.documents import Document
from backend.models.knowledge.entities import Entity
from backend.modules.ontology import create_relationship_type, create_type_definition
from backend.modules.ontology.foundry.chunked_extractor import extract_document_chunked
from backend.modules.ontology.foundry.records import (
    entity_record_response_schema,
    entity_record_system_prompt,
)


def _client(respond):
    return SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=respond)))


def _response(payload):
    return SimpleNamespace(
        choices=[
            SimpleNamespace(
                finish_reason="stop", message=SimpleNamespace(content=json.dumps(payload))
            )
        ]
    )


def test_selected_custom_types_reach_live_extraction_and_bind(
    db_session, project, session_factory, monkeypatch
):
    for name, description in (
        ("inspection_record", "An inspection report about a physical unit."),
        ("equipment_unit", "An individual maintained machine."),
        ("unselected_type", "MUST_NOT_ENTER_PROMPT"),
    ):
        create_type_definition(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            name=name,
            display_name=name.title(),
            description=description,
        )
    create_relationship_type(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="describes_unit",
        display_name="Describes unit",
        from_entity_type="inspection_record",
        to_entity_type="equipment_unit",
        cardinality="many_to_many",
    )
    document = Document(
        project_id=project.id,
        tenant_id=project.tenant_id,
        title="Inspection",
        source_path="/test/inspection.txt",
        processing_status="complete",
        chunk_count=1,
    )
    db_session.add(document)
    db_session.commit()
    calls = []

    def respond(**request):
        calls.append(request)
        prompt = request["messages"][0]["content"]
        assert "An individual maintained machine." in prompt
        assert "An inspection report about a physical unit." in prompt
        assert "MUST_NOT_ENTER_PROMPT" not in prompt
        assert "MUST be exactly one of: person" not in prompt
        schema = request["response_format"]["json_schema"]["schema"]
        assert schema["$defs"]["EntityRecord"]["properties"]["entity_type"]["enum"] == [
            "equipment_unit",
            "inspection_record",
        ]
        assert schema["$defs"]["RecordRelation"]["properties"]["predicate"]["enum"] == [
            "describes_unit"
        ]
        return _response(
            {
                "extraction_state": "complete",
                "notes": "",
                "records": [
                    {
                        "record_id": "r1",
                        "canonical_name": "Inspection A",
                        "entity_type": "inspection_record",
                        "aliases": [],
                    },
                    {
                        "record_id": "r2",
                        "canonical_name": "Pump A",
                        "entity_type": "equipment_unit",
                        "aliases": [],
                    },
                ],
                "relations": [
                    {
                        "subject_record_id": "r1",
                        "predicate": "describes_unit",
                        "object_record_id": "r2",
                        "evidence_context": "Inspection A describes Pump A.",
                        "polarity": "asserted",
                        "qualifiers": {},
                    }
                ],
            }
        )

    monkeypatch.setattr(
        "backend.core.llm.dispatch.get_active_agent",
        lambda session: SimpleNamespace(
            base_url="http://test.local", model="test-model", provider="chatgpt_codex"
        ),
    )
    monkeypatch.setattr(
        "backend.core.llm.client.make_sync_chat_client", lambda agent: _client(respond)
    )
    monkeypatch.setattr(
        "backend.modules.asset_graph.assets.document_entity_resolver.validate_llm_base_url",
        lambda *args, **kwargs: None,
    )
    monkeypatch.setattr(
        "backend.modules.ontology.vocabulary_resolution.project_type_embedding_context",
        lambda *args, **kwargs: None,
    )
    result = asyncio.run(
        resolve_single_pass_document(
            project_id=project.id,
            chunks=[
                {
                    "document_id": str(document.id),
                    "content": "Inspection A describes Pump A.",
                    "metadata_json": {},
                }
            ],
            session_factory=session_factory,
            allowed_entity_types=("inspection_record", "equipment_unit"),
            allowed_relationship_types=("describes_unit",),
        )
    )
    assert len(calls) == 1
    assert result["created"] == 2
    assert result["relationships"] == 1
    assert result["funnel"]["entities_unbound"] == 0
    db_session.expire_all()
    assert {
        row.entity_type
        for row in db_session.exec(select(Entity).where(Entity.project_id == project.id)).all()
    } == {"inspection_record", "equipment_unit"}


def test_every_chunk_keeps_selected_definitions_and_scoped_trace_version():
    scope = {"entity_types": [{"name": "selected_kind", "description": "full description " * 1000}]}
    calls = []

    def respond(**request):
        calls.append(request)
        assert scope["entity_types"][0]["description"] in request["messages"][0]["content"]
        return _response(
            {"extraction_state": "complete", "notes": "", "records": [], "relations": []}
        )

    result = extract_document_chunked(
        _client(respond),
        lambda text: len(text.split()),
        model="test",
        document_id="doc",
        text="First paragraph words.\n\nSecond paragraph words.",
        provider="test",
        max_chunk_tokens=3,
        type_scope=scope,
    )
    assert len(calls) == 2
    assert result.extractor["prompt_version"].endswith(".scoped-v1")
    assert all(trace["prompt_version"].endswith(".scoped-v1") for trace in result.teacher_traces)


def test_unbounded_prompt_and_response_schema_keep_general_vocabulary():
    assert "MUST be exactly one of: person" in entity_record_system_prompt()
    assert (
        "enum"
        not in entity_record_response_schema()["$defs"]["EntityRecord"]["properties"]["entity_type"]
    )
    assert (
        extraction_type_scope(
            object(),
            tenant_id=None,
            project_id=uuid.uuid4(),
            entity_types=("*",),
            relationship_types=(),
        )
        is None
    )


def test_selected_missing_or_deprecated_type_fails_before_inference(db_session, project):
    definition = create_type_definition(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="retired_kind",
        display_name="Retired kind",
    )
    from backend.models.base import utcnow

    definition.deprecated_at = utcnow()
    db_session.add(definition)
    db_session.commit()
    with pytest.raises(ValueError, match="retired_kind"):
        extraction_type_scope(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_types=("retired_kind",),
            relationship_types=(),
        )
    with pytest.raises(ValueError, match="retired_kind"):
        extraction_type_scope(
            db_session,
            tenant_id=uuid.uuid4(),
            project_id=project.id,
            entity_types=("retired_kind",),
            relationship_types=(),
        )


def test_selected_definitions_cannot_cross_project_or_tenant(db_session, project):
    create_type_definition(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="active_kind",
        display_name="Active kind",
    )
    db_session.commit()
    for tenant_id, project_id in ((uuid.uuid4(), project.id), (project.tenant_id, uuid.uuid4())):
        with pytest.raises(ValueError, match="active_kind"):
            extraction_type_scope(
                db_session,
                tenant_id=tenant_id,
                project_id=project_id,
                entity_types=("active_kind",),
                relationship_types=(),
            )


def test_bounded_response_requires_an_explicit_allowed_entity_type():
    schema = entity_record_response_schema(type_scope={"entity_types": [{"name": "custom_kind"}]})
    entity = schema["$defs"]["EntityRecord"]
    assert "entity_type" in entity["required"]
    assert entity["properties"]["entity_type"]["enum"] == ["custom_kind"]
    assert "default" not in entity["properties"]["entity_type"]
