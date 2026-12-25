from __future__ import annotations

import asyncio
import hashlib
import json
import uuid
from types import SimpleNamespace

import pytest

from backend.modules.object_storage import LocalFilesystemBackend
from backend.modules.object_storage.base import StoredObject
from backend.modules.object_storage.tenant_scoped import TenantScopedBackend
from backend.modules.ontology.foundry.extractor import extract_document
from backend.modules.ontology.foundry.merge import merge_chunk_extractions
from backend.modules.ontology.foundry.records import (
    ENTITY_RECORD_PROMPT_VERSION,
    DocumentExtraction,
)
from backend.modules.ontology.foundry.teacher_trace_storage import (
    TEACHER_TRACE_ARTIFACT_SCHEMA,
    TeacherTracePersistenceError,
    persist_teacher_trace_artifact,
)


class _Client:
    def __init__(self, content: str | Exception) -> None:
        self.content = content
        self.requests: list[dict] = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **request):
        self.requests.append(request)
        if isinstance(self.content, Exception):
            raise self.content
        return SimpleNamespace(
            id="response-1",
            model="teacher-model",
            created=123,
            usage={"input_tokens": 10, "output_tokens": 5},
            choices=[
                SimpleNamespace(
                    finish_reason="stop",
                    message=SimpleNamespace(content=self.content),
                )
            ],
        )


def _teacher_payload(name: str = "Alice") -> dict:
    return {
        "extraction_state": "complete",
        "records": [
            {
                "record_id": "r1",
                "canonical_name": name,
                "entity_type": "person",
                "aliases": ["A."],
                "roles": ["witness"],
                "mentions": [{"surface": name, "context": f"{name} testified."}],
                "salient_context": ["Case 17"],
            }
        ],
        "relations": [],
        "notes": "",
    }


def test_extract_document_retains_exact_successful_teacher_interaction() -> None:
    raw = json.dumps(_teacher_payload())
    client = _Client(raw)

    extraction = extract_document(
        client,
        model="teacher-model",
        document_id="doc-1",
        text="Alice testified.",
        provider="codex",
        source_header="Title: Hearing",
    )

    assert len(extraction.teacher_traces) == 1
    trace = extraction.teacher_traces[0]
    assert trace["request"] == client.requests[0]
    assert trace["raw_response"] == raw
    assert trace["parsed_response"]["records"][0]["aliases"] == ["A."]
    assert trace["response_metadata"] == {
        "id": "response-1",
        "model": "teacher-model",
        "created": 123,
        "finish_reason": "stop",
        "usage": {"input_tokens": 10, "output_tokens": 5},
    }
    assert trace["error"] is None


def test_extract_document_retains_request_and_full_provider_failure() -> None:
    client = _Client(RuntimeError("provider reset before response"))

    extraction = extract_document(
        client,
        model="teacher-model",
        document_id="doc-2",
        text="source text",
        provider="codex",
    )

    trace = extraction.teacher_traces[0]
    assert extraction.extraction_state == "failed"
    assert trace["request"] == client.requests[0]
    assert trace["raw_response"] == ""
    assert trace["parsed_response"] is None
    assert trace["error"] == "RuntimeError: provider reset before response"


def test_chunk_merge_retains_every_teacher_call() -> None:
    first = extract_document(
        _Client(json.dumps(_teacher_payload("Alice"))),
        model="teacher-model",
        document_id="doc-3#chunk0",
        text="Alice testified.",
        provider="codex",
    )
    second = extract_document(
        _Client(json.dumps(_teacher_payload("Bob"))),
        model="teacher-model",
        document_id="doc-3#chunk1",
        text="Bob testified.",
        provider="codex",
    )

    merged = merge_chunk_extractions(
        "doc-3",
        [first, second],
        extractor={
            "provider": "codex",
            "model": "teacher-model",
            "prompt_version": ENTITY_RECORD_PROMPT_VERSION,
        },
    )

    assert [trace["document_id"] for trace in merged.teacher_traces] == [
        "doc-3#chunk0",
        "doc-3#chunk1",
    ]


def test_teacher_trace_artifact_is_complete_content_addressed_and_tenant_scoped(
    tmp_path,
) -> None:
    tenant_id = uuid.uuid4()
    project_id = uuid.uuid4()
    document_id = uuid.uuid4()
    run_id = uuid.uuid4()
    extraction = extract_document(
        _Client(json.dumps(_teacher_payload())),
        model="teacher-model",
        document_id=str(document_id),
        text="Alice testified.",
        provider="codex",
    )
    inner = LocalFilesystemBackend(tmp_path)
    storage = TenantScopedBackend(inner)

    ref = persist_teacher_trace_artifact(
        tenant_id=tenant_id,
        project_id=project_id,
        document_id=document_id,
        projection_run_id=run_id,
        extraction=extraction,
        object_storage=storage,
    )

    physical_key = f"tenants/{tenant_id}/{ref['key']}"
    blob = inner.get(physical_key)
    payload = json.loads(blob)
    assert payload["schema"] == TEACHER_TRACE_ARTIFACT_SCHEMA
    assert payload["extraction"]["records"][0]["aliases"] == ["A."]
    assert payload["teacher_traces"][0]["request"]["messages"][1]["content"].endswith(
        "Alice testified."
    )
    assert payload["teacher_traces"][0]["raw_response"] == json.dumps(_teacher_payload())
    assert ref["sha256"] == hashlib.sha256(blob).hexdigest()
    assert ref["size_bytes"] == len(blob)
    assert ref["trace_count"] == 1


def test_teacher_trace_artifact_fails_closed_without_trace() -> None:
    with pytest.raises(TeacherTracePersistenceError, match="no trace payload"):
        persist_teacher_trace_artifact(
            tenant_id=uuid.uuid4(),
            project_id=uuid.uuid4(),
            document_id=uuid.uuid4(),
            projection_run_id=uuid.uuid4(),
            extraction=DocumentExtraction(document_id="doc"),
            object_storage=LocalFilesystemBackend("/tmp/lodge-unused-trace-test"),
        )


class _ShortWriteStorage:
    def put(self, key, data, *, content_type=None):
        return StoredObject(key=key, size=len(data) - 1, content_type=content_type)


def test_teacher_trace_artifact_fails_closed_on_short_write() -> None:
    extraction = extract_document(
        _Client(json.dumps(_teacher_payload())),
        model="teacher-model",
        document_id="doc",
        text="Alice testified.",
        provider="codex",
    )
    with pytest.raises(TeacherTracePersistenceError, match="stored size mismatch"):
        persist_teacher_trace_artifact(
            tenant_id=uuid.uuid4(),
            project_id=uuid.uuid4(),
            document_id=uuid.uuid4(),
            projection_run_id=uuid.uuid4(),
            extraction=extraction,
            object_storage=_ShortWriteStorage(),  # type: ignore[arg-type]
        )


def test_live_resolver_persists_teacher_trace_before_graph_writes(
    monkeypatch: pytest.MonkeyPatch,
    db_session,
    session_factory,
    project,
) -> None:
    from backend.core.ontology.extraction.single_pass import (
        resolve_single_pass_document,
    )

    document_id = uuid.uuid4()
    run_id = uuid.uuid4()
    from backend.models.knowledge.ontology_projections import OntologyProjectionRun

    db_session.add(
        OntologyProjectionRun(
            id=run_id,
            tenant_id=project.tenant_id,
            project_id=project.id,
            source_asset_kind="document",
            source_asset_id=document_id,
            projector_id=f"document_entity_projector:{document_id}",
            write_scope=f"document:{document_id}:entities",
        )
    )
    db_session.commit()
    extraction = extract_document(
        _Client(json.dumps(_teacher_payload())),
        model="teacher-model",
        document_id=str(document_id),
        text="Alice testified.",
        provider="codex",
    )
    order: list[str] = []

    monkeypatch.setattr(
        "backend.modules.ontology.foundry.chunked_extractor.extract_document_chunked",
        lambda *args, **kwargs: extraction,
    )
    monkeypatch.setattr("backend.core.llm.client.make_sync_chat_client", lambda agent: object())
    monkeypatch.setattr(
        "backend.core.llm.dispatch.get_active_agent",
        lambda session: SimpleNamespace(
            base_url="http://llm.local", model="teacher-model", provider="codex"
        ),
    )
    monkeypatch.setattr(
        "backend.modules.asset_graph.assets.document_entity_resolver.validate_llm_base_url",
        lambda url, error_cls=RuntimeError: None,
    )
    monkeypatch.setattr(
        "backend.modules.ontology.vocabulary_resolution.project_type_embedding_context",
        lambda session, *, tenant_id, project_id: None,
    )

    def _store(**kwargs):
        order.append("trace")
        assert kwargs["projection_run_id"] == run_id
        assert kwargs["extraction"] is extraction
        return {"key": "trace.json", "sha256": "abc"}

    def _persist(*args, **kwargs):
        order.append("graph")
        assert order == ["trace", "graph"]
        return {
            "created": 1,
            "merged": 0,
            "relationships": 0,
            "failed_batches": [],
            "run_id": str(run_id),
            "entity_types_touched": ["person"],
        }

    monkeypatch.setattr(
        "backend.modules.ontology.foundry.teacher_trace_storage.persist_teacher_trace_artifact",
        _store,
    )
    monkeypatch.setattr(
        "backend.core.ontology.extraction.single_pass.persist_document_extraction",
        _persist,
    )

    result = asyncio.run(
        resolve_single_pass_document(
            project_id=project.id,
            chunks=[{"document_id": str(document_id), "content": "Alice testified."}],
            session_factory=session_factory,
            projection_envelope=SimpleNamespace(run_id=run_id),
        )
    )

    assert order == ["trace", "graph"]
    assert result["teacher_trace_artifact"] == {
        "key": "trace.json",
        "sha256": "abc",
    }
    db_session.expire_all()
    stored_run = db_session.get(OntologyProjectionRun, run_id)
    assert stored_run is not None
    assert stored_run.metadata_json["teacher_trace_artifact"] == {
        "key": "trace.json",
        "sha256": "abc",
    }
