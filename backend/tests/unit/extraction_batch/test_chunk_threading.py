"""Chunk-size threading: resolve_single_pass_document forwards max_chunk_tokens.

The single-pass resolver must pass the requested re-chunk window down to
``extract_document_chunked``, and fall back to the ``extraction_chunk_size_tokens``
setting when the caller (the sensor path) passes None.
"""

from __future__ import annotations

import asyncio
import uuid
from types import SimpleNamespace

import pytest
from sqlmodel import Session

from backend.config import settings
from backend.core.ontology.extraction.single_pass import resolve_single_pass_document
from backend.models.projects.projects import Project


def _patch_extractor_stack(monkeypatch: pytest.MonkeyPatch) -> dict[str, int | bool]:
    captured: dict[str, int | bool] = {}

    def _fake_extract(
        client,
        count_tokens,
        *,
        model,
        document_id,
        text,
        provider,
        max_chunk_tokens,
        use_response_schema,
        source_header,
        type_scope,
        on_progress=None,
    ):
        if on_progress:
            on_progress(0, 2, 0)
            on_progress(1, 2, 3)
        captured["window"] = max_chunk_tokens
        captured["schema"] = use_response_schema
        return SimpleNamespace(
            records=[],
            relations=[],
            extractor={},
            extraction_state="complete",
            notes="",
        )

    monkeypatch.setattr(
        "backend.modules.ontology.foundry.chunked_extractor.extract_document_chunked",
        _fake_extract,
    )
    monkeypatch.setattr("backend.core.llm.client.make_sync_chat_client", lambda agent: object())
    monkeypatch.setattr(
        "backend.core.llm.dispatch.get_active_agent",
        lambda session: SimpleNamespace(base_url="http://llm.local", model="m", provider="p"),
    )
    monkeypatch.setattr(
        "backend.modules.asset_graph.assets.document_entity_resolver.validate_llm_base_url",
        lambda url, error_cls=RuntimeError: None,
    )
    monkeypatch.setattr(
        "backend.modules.ontology.vocabulary_resolution.project_type_embedding_context",
        lambda session, *, tenant_id, project_id: None,
    )
    monkeypatch.setattr(
        "backend.core.ontology.extraction.single_pass.persist_document_extraction",
        lambda *args, **kwargs: {
            "created": 1,
            "merged": 0,
            "relationships": 0,
            "failed_batches": [],
            "run_id": "run",
            "entity_types_touched": [],
        },
    )
    return captured


def _run(session_factory, project: Project, max_chunk_tokens, on_progress=None):
    chunks = [{"document_id": str(uuid.uuid4()), "content": "hello world"}]
    return asyncio.run(
        resolve_single_pass_document(
            project_id=project.id,
            chunks=chunks,
            session_factory=session_factory,
            max_chunk_tokens=max_chunk_tokens,
            on_progress=on_progress,
        )
    )


def test_forwards_explicit_window(
    monkeypatch: pytest.MonkeyPatch, session_factory, project: Project
) -> None:
    captured = _patch_extractor_stack(monkeypatch)
    _run(session_factory, project, 1234)
    assert captured["window"] == 1234
    assert captured["schema"] is False


def test_falls_back_to_setting_when_none(
    monkeypatch: pytest.MonkeyPatch, session_factory, project: Project, db_session: Session
) -> None:
    captured = _patch_extractor_stack(monkeypatch)
    monkeypatch.setattr(settings, "extraction_chunk_size_tokens", 4321)
    _run(session_factory, project, None)
    assert captured["window"] == 4321


def test_forwards_progress_without_replacing_it_with_write_counts(
    monkeypatch: pytest.MonkeyPatch, session_factory, project: Project
) -> None:
    _patch_extractor_stack(monkeypatch)
    progress = []
    _run(session_factory, project, 1234, lambda *counts: progress.append(counts))
    assert progress == [(0, 2, 0), (1, 2, 3)]
