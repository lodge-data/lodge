"""Extraction v2: token-aware chunking, cross-chunk merge, chunked path."""

from __future__ import annotations

import json
from types import SimpleNamespace

from backend.modules.ontology.foundry.chunked_extractor import (
    extract_document_chunked,
)
from backend.modules.ontology.foundry.chunking import chunk_document
from backend.modules.ontology.foundry.merge import merge_chunk_extractions
from backend.modules.ontology.foundry.records import DocumentExtraction


def _word_tokens(value: str) -> int:
    return max(1, round(len(value.split()) / 0.75))


def test_short_document_is_a_single_non_continuation_chunk() -> None:
    chunks = chunk_document("Short doc about Jasper Welby.", _word_tokens)
    assert len(chunks) == 1
    assert chunks[0].is_continuation is False


def test_long_document_splits_on_structure_with_overlap() -> None:
    section = "Word " * 400  # ~533 tokens per section
    text = "\n\n".join(f"# Section {i}\n{section}" for i in range(8))

    chunks = chunk_document(text, _word_tokens, max_chunk_tokens=800, overlap_tokens=50)

    assert len(chunks) > 1
    assert chunks[0].is_continuation is False
    assert all(c.is_continuation for c in chunks[1:])
    # Headings are preserved as boundaries (each chunk starts at one).
    assert any("# Section" in c.text for c in chunks)


def _extraction(document_id: str, records: list[dict], relations: list[dict]) -> DocumentExtraction:
    return DocumentExtraction.model_validate(
        {
            "document_id": document_id,
            "extraction_state": "complete",
            "records": records,
            "relations": relations,
            "extractor": {"provider": "test"},
        }
    )


def test_merge_folds_cross_chunk_duplicate_and_stitches_relation() -> None:
    # Chunk 0 names "Mark Millbrook, M.D." and the employer; chunk 1 names
    # the same person as "Dr. M" (alias overlap) and asserts the relation
    # across what were two chunk-local record ids.
    chunk0 = _extraction(
        "doc#chunk0",
        [
            {
                "record_id": "r1",
                "canonical_name": "Mark Millbrook, M.D.",
                "entity_type": "person",
                "aliases": ["Dr. M"],
                "mentions": [{"surface": "Mark Millbrook, M.D.", "context": "retained"}],
            },
            {
                "record_id": "r2",
                "canonical_name": "Acme Health",
                "entity_type": "organization",
                "aliases": [],
                "mentions": [{"surface": "Acme Health", "context": "employer"}],
            },
        ],
        [],
    )
    chunk1 = _extraction(
        "doc#chunk1",
        [
            {
                "record_id": "r1",
                "canonical_name": "Dr. M",
                "entity_type": "person",
                "aliases": ["the deponent"],
                "mentions": [{"surface": "Dr. M", "context": "testified"}],
            },
            {
                "record_id": "r2",
                "canonical_name": "Acme Health",
                "entity_type": "organization",
                "aliases": [],
                "mentions": [],
            },
        ],
        [
            {
                "subject_record_id": "r1",
                "predicate": "employed_by",
                "object_record_id": "r2",
            }
        ],
    )

    merged = merge_chunk_extractions("doc", [chunk0, chunk1], extractor={"provider": "test"})

    # One person (folded), one org — not three records.
    people = [r for r in merged.records if r.entity_type == "person"]
    assert len(people) == 1
    assert set(people[0].aliases) >= {"Dr. M", "the deponent"}
    assert len(people[0].mentions) == 2  # mentions unioned across chunks
    # The relation survived with re-pointed canonical ids.
    assert len(merged.relations) == 1
    rel = merged.relations[0]
    assert rel.subject_record_id == people[0].record_id
    assert merged.relations[0].predicate == "employed_by"
    assert merged.extraction_state == "complete"


def test_merge_drops_relation_with_vanished_endpoint_and_marks_partial() -> None:
    good = _extraction(
        "doc#chunk0",
        [
            {
                "record_id": "r1",
                "canonical_name": "Jasper Welby",
                "entity_type": "person",
                "aliases": [],
                "mentions": [],
            }
        ],
        [
            {
                "subject_record_id": "r1",
                "predicate": "plays_for",
                "object_record_id": "r9",  # never extracted as a record
            }
        ],
    )
    failed = DocumentExtraction.model_validate(
        {
            "document_id": "doc#chunk1",
            "extraction_state": "failed",
            "records": [],
            "relations": [],
            "extractor": {"provider": "test"},
            "notes": "timeout",
        }
    )

    merged = merge_chunk_extractions("doc", [good, failed], extractor={"provider": "test"})

    assert merged.relations == []  # dangling endpoint dropped
    assert merged.extraction_state == "failed"  # no partial chunk set may be projected
    assert "timeout" in merged.notes


class _FakeClient:
    """Returns a canned per-chunk extraction; records prompts seen."""

    def __init__(self, responses: list[str]):
        self._responses = list(responses)
        self.prompts: list[str] = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        self.prompts.append(kwargs["messages"][1]["content"])
        body = self._responses.pop(0)
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=body))])


def test_chunked_extractor_carries_roster_and_merges() -> None:
    section = "Word " * 400
    text = "\n\n".join(f"# Section {i}\n{section}" for i in range(6))
    responses = [
        json.dumps(
            {
                "extraction_state": "complete",
                "notes": "",
                "records": [
                    {
                        "record_id": "r1",
                        "canonical_name": "Mark Millbrook, M.D.",
                        "entity_type": "person",
                        "aliases": ["Dr. M"],
                        "mentions": [{"surface": "Dr. M", "context": "x"}],
                    }
                ],
                "relations": [],
            }
        )
    ] * 6
    client = _FakeClient(responses)

    merged = extract_document_chunked(
        client,
        _word_tokens,
        model="fake",
        document_id="doc-1",
        text=text,
        provider="openai-compatible",
        max_chunk_tokens=800,
    )

    assert len(client.prompts) > 1  # actually chunked
    # Continuation chunks carry the roster note.
    assert any("already identified earlier" in prompt for prompt in client.prompts[1:])
    assert "Mark Millbrook, M.D." in client.prompts[1]
    # All chunks named the same person -> one merged record.
    people = [r for r in merged.records if r.entity_type == "person"]
    assert len(people) == 1
    assert merged.extractor["chunks"] == str(len(client.prompts))


def test_progress_is_reported_before_and_after_each_extraction_call(monkeypatch) -> None:
    from backend.modules.ontology.foundry import chunked_extractor as module

    events = []
    calls = []
    chunks = [SimpleNamespace(text="first", index=0), SimpleNamespace(text="second", index=1)]
    monkeypatch.setattr(module, "chunk_document", lambda *args, **kwargs: chunks)

    def extract(*args, **kwargs):
        calls.append(len(events))
        return _extraction(kwargs["document_id"], [], [])

    monkeypatch.setattr(module, "extract_document", extract)
    module.extract_document_chunked(
        None,
        _word_tokens,
        model="fake",
        document_id="doc",
        text="text",
        provider="test",
        on_progress=lambda *values: events.append(values),
    )
    assert calls == [1, 2]
    assert events == [(0, 2, 0), (1, 2, 0), (2, 2, 0)]


def test_single_call_reports_its_real_chunk_total(monkeypatch) -> None:
    from backend.modules.ontology.foundry import chunked_extractor as module

    events = []
    monkeypatch.setattr(
        module, "extract_document", lambda *args, **kwargs: _extraction("doc", [], [])
    )
    module.extract_document_chunked(
        None,
        _word_tokens,
        model="fake",
        document_id="doc",
        text="short",
        provider="test",
        on_progress=lambda *values: events.append(values),
    )
    assert events == [(0, 1, 0), (1, 1, 0)]


def test_operator_cancellation_at_a_chunk_boundary_stops_the_next_call(monkeypatch) -> None:
    import pytest

    from backend.modules.ontology.foundry import chunked_extractor as module

    monkeypatch.setattr(
        module,
        "chunk_document",
        lambda *args, **kwargs: [
            SimpleNamespace(text="one", index=0),
            SimpleNamespace(text="two", index=1),
        ],
    )
    calls = []
    monkeypatch.setattr(
        module,
        "extract_document",
        lambda *args, **kwargs: (
            calls.append(kwargs["document_id"]) or _extraction(kwargs["document_id"], [], [])
        ),
    )

    def progress(done, total, records):
        if done == 1:
            raise RuntimeError("operator cancelled")

    with pytest.raises(RuntimeError, match="operator cancelled"):
        module.extract_document_chunked(
            None,
            _word_tokens,
            model="fake",
            document_id="doc",
            text="text",
            provider="test",
            on_progress=progress,
        )
    assert calls == ["doc#chunk0"]
