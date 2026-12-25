from __future__ import annotations

import asyncio
import json
import uuid
from contextlib import nullcontext
from types import SimpleNamespace

import pytest
from sqlmodel import Session, select

from backend.core.ingestion import codex_pdf_extraction as extraction
from backend.core.ingestion.codex_pdf_checkpoints import (
    load_page_checkpoints,
    save_page_checkpoint,
)
from backend.core.ingestion.codex_pdf_contract import (
    CODEX_VISION_PROMPT_VERSION,
    CodexVisionPolicy,
    codex_vision_policy,
)
from backend.core.ingestion.codex_pdf_response import CodexResponseError, parse_strict_response
from backend.core.ingestion.document_persistence import mark_staged_document_failed
from backend.core.ingestion.extraction_capacity import extraction_capacity
from backend.core.ingestion.partition_types import Chunk, Element
from backend.models.documents.documents import Document, DocumentElement
from backend.models.projects.projects import Project


class _FakeCompletions:
    def __init__(self, outputs: list[dict]) -> None:
        self.outputs = outputs
        self.calls: list[dict] = []

    async def create(self, **kwargs):
        self.calls.append(kwargs)
        output = self.outputs.pop(0)
        content = output if isinstance(output, str) else json.dumps(output)
        return SimpleNamespace(
            id=f"resp_{len(self.calls)}",
            choices=[SimpleNamespace(message=SimpleNamespace(content=content))],
        )


def _fake_client(outputs: list[dict]):
    completions = _FakeCompletions(outputs)
    return SimpleNamespace(chat=SimpleNamespace(completions=completions)), completions


def _chunk_pages(elements, **kwargs):
    del kwargs
    return [
        Chunk(
            text=element.text,
            index=index,
            token_count=len(element.text.split()),
            metadata_json={"page_numbers": [element.page_number]},
        )
        for index, element in enumerate(elements)
    ]


def test_codex_policy_is_explicit_and_bounded() -> None:
    assert codex_vision_policy(None).enabled is False
    policy = codex_vision_policy(
        {
            "engine": "codex_vision",
            "model": " gpt-5.4 ",
            "verification": "all",
            "detail": "original",
            "dpi": 900,
            "parallel_pages": 99,
        }
    )
    assert policy == CodexVisionPolicy(
        enabled=True,
        model="gpt-5.4",
        verification="all",
        detail="original",
        dpi=400,
        parallel_pages=16,
    )
    assert codex_vision_policy({"engine": "codex_vision", "parallel_pages": 0}).parallel_pages == 1


def test_page_checkpoint_round_trip_and_policy_invalidation(
    db_session: Session,
    session_factory,
    project: Project,
) -> None:
    document = Document(
        title="scan.pdf",
        source_path="azure://scan.pdf",
        mime_type="application/pdf",
        project_id=project.id,
        tenant_id=project.tenant_id,
        content_hash="source-sha",
        processing_status="pending",
    )
    db_session.add(document)
    db_session.commit()
    db_session.refresh(document)
    policy = CodexVisionPolicy(enabled=True, verification="all", dpi=300)
    element = Element(
        element_id="codex-vision-page-1",
        index=0,
        element_type="PageTranscription",
        text="Complete\x00 page text",
        text_as_html=None,
        parent_element_id=None,
        section_path=[],
        page_number=1,
        metadata_json={
            "source": "codex_vision",
            "source_content_sha256": "source-sha",
            "prompt_version": CODEX_VISION_PROMPT_VERSION,
            "model": "gpt-5.5",
            "verification": "all",
            "detail": "original",
            "dpi": 300,
            "needs_review": False,
            "raw_extraction_response": '{"transcription":"Complete\u0000 page text"}',
            "blocks": [{"text": "Nested\x00 evidence"}],
        },
    )

    save_page_checkpoint(
        session_factory=session_factory,
        document_id=document.id,
        element=element,
    )
    loaded = load_page_checkpoints(
        session_factory=session_factory,
        document_id=document.id,
        source_hash="source-sha",
        model="gpt-5.5",
        policy=policy,
    )

    assert loaded[1].text == "Complete page text"
    assert loaded[1].metadata_json["raw_extraction_response"] == (
        '{"transcription":"Complete page text"}'
    )
    assert loaded[1].metadata_json["blocks"] == [{"text": "Nested evidence"}]
    assert (
        load_page_checkpoints(
            session_factory=session_factory,
            document_id=document.id,
            source_hash="different-source",
            model="gpt-5.5",
            policy=policy,
        )
        == {}
    )
    rows = db_session.exec(
        select(DocumentElement).where(DocumentElement.document_id == document.id)
    ).all()
    assert len(rows) == 1


def test_staged_document_failure_is_explicit_and_postgres_safe(
    db_session: Session,
    project: Project,
) -> None:
    document = Document(
        title="failed-scan.pdf",
        source_path="azure://failed-scan.pdf",
        mime_type="application/pdf",
        project_id=project.id,
        tenant_id=project.tenant_id,
        content_hash="source-sha",
        chunk_count=0,
        processing_status="pending",
    )
    db_session.add(document)
    db_session.commit()
    db_session.refresh(document)

    mark_staged_document_failed(
        session=db_session,
        document_id=document.id,
        processing_error="checkpoint\x00 persistence failed",
    )
    db_session.commit()
    db_session.refresh(document)

    assert document.processing_status == "failed"
    assert document.processing_error == "checkpoint persistence failed"
    assert document.chunk_count == 0


def test_strict_response_rejects_wrong_field_types() -> None:
    raw = json.dumps(
        {
            "transcription": ["not", "text"],
            "blocks": [],
            "uncertainties": [],
            "needs_review": False,
        }
    )
    with pytest.raises(CodexResponseError, match="must be a string"):
        parse_strict_response(
            raw,
            required={"transcription", "blocks", "uncertainties", "needs_review"},
        )


class _ConcurrentCompletions:
    def __init__(self) -> None:
        self.active = 0
        self.max_active = 0

    async def create(self, **kwargs):
        prompt = kwargs["messages"][1]["content"][0]["text"]
        page_number = int(prompt.split("Transcribe page ", 1)[1].split(" ", 1)[0])
        self.active += 1
        self.max_active = max(self.max_active, self.active)
        try:
            await asyncio.sleep(0.02)
        finally:
            self.active -= 1
        output = {
            "transcription": f"Page {page_number}",
            "blocks": [],
            "uncertainties": [],
            "needs_review": False,
        }
        return SimpleNamespace(
            id=f"resp_{page_number}",
            choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(output)))],
        )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("global_limit", "expected_maximum"),
    [(None, 2), (1, 1)],
)
async def test_visual_extraction_bounds_parallel_pages_and_orders_results(
    monkeypatch,
    global_limit: int | None,
    expected_maximum: int,
) -> None:
    completions = _ConcurrentCompletions()
    client = SimpleNamespace(chat=SimpleNamespace(completions=completions))
    saved: list[Element] = []
    monkeypatch.setattr(extraction, "_pdf_page_count", lambda data, filename: 4)
    monkeypatch.setattr(
        extraction,
        "_render_pdf_page",
        lambda data, page_number, dpi: f"image-{page_number}".encode(),
    )
    monkeypatch.setattr(extraction, "load_page_checkpoints", lambda **kwargs: {})
    monkeypatch.setattr(
        extraction,
        "save_page_checkpoint",
        lambda **kwargs: saved.append(kwargs["element"]) or kwargs["element"],
    )
    monkeypatch.setattr(
        extraction,
        "get_codex_vision_agent",
        lambda session, model: SimpleNamespace(
            provider="chatgpt_codex",
            model="gpt-5.5",
            supports_vision=True,
        ),
    )
    monkeypatch.setattr(extraction, "make_async_chat_client", lambda agent: client)

    capacity = nullcontext() if global_limit is None else extraction_capacity(global_limit)
    with capacity:
        result = await extraction.partition_pdf_with_codex_vision(
            b"pdf",
            "scan.pdf",
            document_id=uuid.uuid4(),
            session_factory=lambda: _NullSession(),
            policy=CodexVisionPolicy(enabled=True, parallel_pages=2),
            count_tokens=lambda text: 1,
            chunk_page_elements=_chunk_pages,
            chunk_size_tokens=500,
            chunk_overlap_tokens=50,
        )

    assert completions.max_active == expected_maximum
    assert [element.page_number for element in result.elements] == [1, 2, 3, 4]
    assert [element.text for element in result.elements] == [
        "Page 1",
        "Page 2",
        "Page 3",
        "Page 4",
    ]
    assert len(saved) == 4
    assert result.metadata_json["structure_summary"]["parallel_pages"] == 2


@pytest.mark.asyncio
async def test_visual_extraction_cancels_sibling_requests_after_page_failure(monkeypatch) -> None:
    page_two_started = asyncio.Event()
    page_two_cancelled = asyncio.Event()

    class FailingCompletions:
        async def create(self, **kwargs):
            prompt = kwargs["messages"][1]["content"][0]["text"]
            page_number = int(prompt.split("Transcribe page ", 1)[1].split(" ", 1)[0])
            if page_number == 1:
                await page_two_started.wait()
                raise RuntimeError("page one failed")
            page_two_started.set()
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                page_two_cancelled.set()
                raise

    client = SimpleNamespace(chat=SimpleNamespace(completions=FailingCompletions()))
    monkeypatch.setattr(extraction, "_pdf_page_count", lambda data, filename: 2)
    monkeypatch.setattr(extraction, "_render_pdf_page", lambda *args: b"page-image")
    monkeypatch.setattr(extraction, "load_page_checkpoints", lambda **kwargs: {})
    monkeypatch.setattr(
        extraction,
        "save_page_checkpoint",
        lambda **kwargs: kwargs["element"],
    )
    monkeypatch.setattr(
        extraction,
        "get_codex_vision_agent",
        lambda session, model: SimpleNamespace(
            provider="chatgpt_codex",
            model="gpt-5.5",
            supports_vision=True,
        ),
    )
    monkeypatch.setattr(extraction, "make_async_chat_client", lambda agent: client)

    with pytest.raises(extraction.CodexVisionExtractionError, match="page one failed"):
        await extraction.partition_pdf_with_codex_vision(
            b"pdf",
            "scan.pdf",
            document_id=uuid.uuid4(),
            session_factory=lambda: _NullSession(),
            policy=CodexVisionPolicy(enabled=True, parallel_pages=2),
            count_tokens=lambda text: 1,
            chunk_page_elements=_chunk_pages,
            chunk_size_tokens=500,
            chunk_overlap_tokens=50,
        )

    assert page_two_cancelled.is_set()


@pytest.mark.asyncio
async def test_visual_extraction_verifies_and_checkpoints_every_page(monkeypatch) -> None:
    client, completions = _fake_client(
        [
            {
                "transcription": "JANE DOE\nMEMORANDUM",
                "blocks": [{"kind": "heading", "position": "top", "text": "JANE DOE"}],
                "uncertainties": [],
                "needs_review": False,
            },
            {
                "corrected_transcription": "JANE DOE\nMEMORANDUM.",
                "issues": ["Added visible terminal punctuation."],
                "needs_review": False,
            },
        ]
    )
    saved: list[Element] = []
    progress: list[dict] = []
    monkeypatch.setattr(extraction, "_pdf_page_count", lambda data, filename: 1)
    monkeypatch.setattr(extraction, "_render_pdf_page", lambda *args: b"page-image")
    monkeypatch.setattr(extraction, "load_page_checkpoints", lambda **kwargs: {})
    monkeypatch.setattr(
        extraction,
        "save_page_checkpoint",
        lambda **kwargs: saved.append(kwargs["element"]) or kwargs["element"],
    )
    monkeypatch.setattr(
        extraction,
        "get_codex_vision_agent",
        lambda session, model: SimpleNamespace(
            provider="chatgpt_codex",
            model="gpt-5.5",
            supports_vision=True,
        ),
    )
    monkeypatch.setattr(extraction, "make_async_chat_client", lambda agent: client)

    result = await extraction.partition_pdf_with_codex_vision(
        b"pdf",
        "scan.pdf",
        document_id=uuid.uuid4(),
        session_factory=lambda: _NullSession(),
        policy=CodexVisionPolicy(enabled=True, verification="all"),
        count_tokens=lambda text: len(text.split()),
        chunk_page_elements=_chunk_pages,
        chunk_size_tokens=500,
        chunk_overlap_tokens=50,
        on_progress=progress.append,
    )

    assert len(completions.calls) == 2
    assert completions.calls[0]["messages"][1]["content"][1]["image_url"]["detail"] == ("original")
    assert result.elements[0].text == "JANE DOE\nMEMORANDUM."
    assert result.elements[0].metadata_json["prompt_version"] == CODEX_VISION_PROMPT_VERSION
    assert result.elements[0].metadata_json["extraction_response_id"] == "resp_1"
    assert result.elements[0].metadata_json["verification_response_id"] == "resp_2"
    assert saved == result.elements
    assert progress == [
        {
            "phase": "codex_visual_extraction",
            "page_number": 1,
            "page_count": 1,
            "pages_completed": 1,
            "status": "complete",
        }
    ]


@pytest.mark.asyncio
async def test_visual_extraction_retries_invalid_structured_response_once(monkeypatch) -> None:
    client, completions = _fake_client(
        [
            "not json",
            {
                "transcription": "Recovered page",
                "blocks": [],
                "uncertainties": [],
                "needs_review": False,
            },
        ]
    )
    monkeypatch.setattr(extraction, "_pdf_page_count", lambda data, filename: 1)
    monkeypatch.setattr(extraction, "_render_pdf_page", lambda *args: b"page-image")
    monkeypatch.setattr(extraction, "load_page_checkpoints", lambda **kwargs: {})
    monkeypatch.setattr(
        extraction,
        "save_page_checkpoint",
        lambda **kwargs: kwargs["element"],
    )
    monkeypatch.setattr(
        extraction,
        "get_codex_vision_agent",
        lambda session, model: SimpleNamespace(
            provider="chatgpt_codex",
            model="gpt-5.5",
            supports_vision=True,
        ),
    )
    monkeypatch.setattr(extraction, "make_async_chat_client", lambda agent: client)

    result = await extraction.partition_pdf_with_codex_vision(
        b"pdf",
        "scan.pdf",
        document_id=uuid.uuid4(),
        session_factory=lambda: _NullSession(),
        policy=CodexVisionPolicy(enabled=True, verification="flagged"),
        count_tokens=lambda text: 1,
        chunk_page_elements=_chunk_pages,
        chunk_size_tokens=500,
        chunk_overlap_tokens=50,
    )

    assert result.elements[0].text == "Recovered page"
    assert len(completions.calls) == 2


@pytest.mark.asyncio
async def test_checkpoint_failure_becomes_document_extraction_error(monkeypatch) -> None:
    client, _completions = _fake_client(
        [
            {
                "transcription": "Page text",
                "blocks": [],
                "uncertainties": [],
                "needs_review": False,
            }
        ]
    )
    monkeypatch.setattr(extraction, "_pdf_page_count", lambda data, filename: 1)
    monkeypatch.setattr(extraction, "_render_pdf_page", lambda *args: b"page-image")
    monkeypatch.setattr(extraction, "load_page_checkpoints", lambda **kwargs: {})
    monkeypatch.setattr(
        extraction,
        "save_page_checkpoint",
        lambda **kwargs: (_ for _ in ()).throw(RuntimeError("database unavailable")),
    )
    monkeypatch.setattr(
        extraction,
        "get_codex_vision_agent",
        lambda session, model: SimpleNamespace(
            provider="chatgpt_codex",
            model="gpt-5.5",
            supports_vision=True,
        ),
    )
    monkeypatch.setattr(extraction, "make_async_chat_client", lambda agent: client)

    with pytest.raises(
        extraction.CodexVisionExtractionError,
        match="Could not persist page 1 checkpoint",
    ):
        await extraction.partition_pdf_with_codex_vision(
            b"pdf",
            "scan.pdf",
            document_id=uuid.uuid4(),
            session_factory=lambda: _NullSession(),
            policy=CodexVisionPolicy(enabled=True, verification="flagged"),
            count_tokens=lambda text: 1,
            chunk_page_elements=_chunk_pages,
            chunk_size_tokens=500,
            chunk_overlap_tokens=50,
        )


@pytest.mark.asyncio
async def test_visual_extraction_reuses_matching_page_checkpoint(monkeypatch) -> None:
    checkpoint = Element(
        element_id="codex-vision-page-1",
        index=0,
        element_type="PageTranscription",
        text="Already transcribed",
        text_as_html=None,
        parent_element_id=None,
        section_path=[],
        page_number=1,
        metadata_json={"source": "codex_vision", "needs_review": False},
    )
    client, completions = _fake_client([])
    monkeypatch.setattr(extraction, "_pdf_page_count", lambda data, filename: 1)
    monkeypatch.setattr(
        extraction,
        "load_page_checkpoints",
        lambda **kwargs: {1: checkpoint},
    )
    monkeypatch.setattr(
        extraction,
        "get_codex_vision_agent",
        lambda session, model: SimpleNamespace(
            provider="chatgpt_codex",
            model="gpt-5.5",
            supports_vision=True,
        ),
    )
    monkeypatch.setattr(extraction, "make_async_chat_client", lambda agent: client)

    result = await extraction.partition_pdf_with_codex_vision(
        b"pdf",
        "scan.pdf",
        document_id=uuid.uuid4(),
        session_factory=lambda: _NullSession(),
        policy=CodexVisionPolicy(enabled=True),
        count_tokens=lambda text: 1,
        chunk_page_elements=_chunk_pages,
        chunk_size_tokens=500,
        chunk_overlap_tokens=50,
    )

    assert result.elements == [checkpoint]
    assert completions.calls == []


@pytest.mark.asyncio
async def test_visual_extraction_stops_before_model_call_when_cancelled(monkeypatch) -> None:
    monkeypatch.setattr(extraction, "_pdf_page_count", lambda data, filename: 1)
    monkeypatch.setattr(
        extraction,
        "get_codex_vision_agent",
        lambda session, model: SimpleNamespace(
            provider="chatgpt_codex",
            model="gpt-5.5",
            supports_vision=True,
        ),
    )
    monkeypatch.setattr(extraction, "make_async_chat_client", lambda agent: object())
    monkeypatch.setattr(extraction, "load_page_checkpoints", lambda **kwargs: {})

    with pytest.raises(extraction.CodexVisionExtractionCancelled):
        await extraction.partition_pdf_with_codex_vision(
            b"pdf",
            "scan.pdf",
            document_id=uuid.uuid4(),
            session_factory=lambda: _NullSession(),
            policy=CodexVisionPolicy(enabled=True),
            count_tokens=lambda text: 1,
            chunk_page_elements=_chunk_pages,
            chunk_size_tokens=500,
            chunk_overlap_tokens=50,
            should_cancel=lambda: True,
        )


class _NullSession:
    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        del exc_type, exc, tb
        return False
