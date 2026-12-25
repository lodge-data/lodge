"""Anthropic batch extraction: request building, result parsing, snapshot."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.modules.ontology.foundry.datasets import verify_snapshot
from backend.modules.ontology.foundry.records import ENTITY_RECORD_PROMPT_VERSION
from backend.scripts.ontology.ontology_extract_batch_anthropic import (
    build_request_params,
    parse_batch_result,
    write_snapshot,
)

_RESPONSE = {
    "extraction_state": "complete",
    "notes": "",
    "records": [
        {
            "record_id": "r1",
            "canonical_name": "Mark Millbrook, M.D.",
            "entity_type": "person",
            "aliases": ["Dr. M"],
            "same_as": [
                {"name": "Dr. M", "basis": "The document identifies Dr. M as Mark Millbrook, M.D."}
            ],
            "mentions": [
                {"surface": "Dr. M", "context": "Dr. M testified"},
                {"surface": "Mark Millbrook, M.D.", "context": "Mark Millbrook, M.D. retained"},
            ],
        }
    ],
    "relations": [],
}


def test_build_request_caches_system_and_preserves_document() -> None:
    params = build_request_params(
        {"id": "doc-1", "text": "x" * 100},
        model="claude-haiku-4-5",
        max_document_chars=100,
        max_output_tokens=4096,
    )

    assert params["model"] == "claude-haiku-4-5"
    # System prompt is a cached block (the bulk-extraction cost lever).
    assert params["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert "CONSOLIDATE" in params["system"][0]["text"]
    user = params["messages"][0]["content"]
    assert "x" * 100 in user
    assert "truncated" not in user

    with pytest.raises(ValueError, match="document doc-1 has 100 characters"):
        build_request_params(
            {"id": "doc-1", "text": "x" * 100},
            model="claude-haiku-4-5",
            max_document_chars=10,
            max_output_tokens=4096,
        )


def _result(text: str, result_type: str = "succeeded"):
    message = SimpleNamespace(content=[SimpleNamespace(type="text", text=text)])
    return SimpleNamespace(type=result_type, message=message)


def test_parse_batch_result_success_and_failure() -> None:
    extractor = {"provider": "anthropic-batch", "model": "claude-haiku-4-5"}

    ok = parse_batch_result("doc-1", _result(json.dumps(_RESPONSE)), extractor=extractor)
    assert ok.extraction_state == "complete"
    assert ok.records[0].aliases == ["Dr. M"]
    assert ok.extractor["provider"] == "anthropic-batch"

    errored = parse_batch_result("doc-2", SimpleNamespace(type="errored"), extractor=extractor)
    assert errored.extraction_state == "failed"
    assert "errored" in errored.notes

    malformed = parse_batch_result("doc-3", _result("not json"), extractor=extractor)
    assert malformed.extraction_state == "failed"
    assert "parse error" in malformed.notes


def test_write_snapshot_produces_verifiable_foundry_snapshot(tmp_path: Path) -> None:
    extractor = {"provider": "anthropic-batch", "model": "claude-haiku-4-5"}
    extractions = [
        parse_batch_result("doc-1", _result(json.dumps(_RESPONSE)), extractor=extractor),
        parse_batch_result("doc-2", SimpleNamespace(type="errored"), extractor=extractor),
    ]

    manifest = write_snapshot(tmp_path, extractions)

    assert manifest["files"]["extractions.jsonl"]["rows"] == 1
    assert manifest["files"]["failures.jsonl"]["rows"] == 1
    # Coref pairs are generated, so the batch snapshot feeds the foundry
    # identically to the dev path.
    assert manifest["files"]["coref_pairs.jsonl"]["rows"] > 0
    assert verify_snapshot(tmp_path)["prompt_version"] == ENTITY_RECORD_PROMPT_VERSION


def test_submit_refuses_duplicate_and_resume_reattaches(tmp_path: Path) -> None:
    """A submitted batch is money already spent: a leftover batch_id file
    blocks re-submission, and --resume-batch-id re-attaches without
    creating a new batch."""

    import pytest

    from backend.scripts.ontology.ontology_extract_batch_anthropic import submit_and_collect

    (tmp_path / "batch_id.txt").write_text("batch_abc\n")
    with pytest.raises(SystemExit, match="resume-batch-id"):
        submit_and_collect(
            object(),
            [],
            model="claude-haiku-4-5",
            max_document_chars=100,
            max_output_tokens=100,
            poll_seconds=0,
            snapshot_dir=tmp_path,
        )

    class _Batches:
        def __init__(self) -> None:
            self.created = 0

        def create(self, **kw):
            raise AssertionError("resume must not create a new batch")

        def retrieve(self, batch_id):
            assert batch_id == "batch_abc"
            return SimpleNamespace(processing_status="ended")

        def results(self, batch_id):
            assert batch_id == "batch_abc"
            return [
                SimpleNamespace(
                    custom_id="doc-1",
                    result=_result(json.dumps(_RESPONSE)),
                )
            ]

    client = SimpleNamespace(messages=SimpleNamespace(batches=_Batches()))
    extractions = submit_and_collect(
        client,
        [],
        model="claude-haiku-4-5",
        max_document_chars=100,
        max_output_tokens=100,
        poll_seconds=0,
        snapshot_dir=tmp_path,
        resume_batch_id="batch_abc",
    )
    assert len(extractions) == 1
    assert extractions[0].extraction_state == "complete"
