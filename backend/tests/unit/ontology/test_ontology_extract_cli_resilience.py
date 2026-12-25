"""Extraction CLI: incremental persistence and the 429 circuit breaker."""

from __future__ import annotations

import json
from pathlib import Path

import backend.scripts.ontology.ontology_entity_record_extract as cli
from backend.modules.ontology.foundry.records import DocumentExtraction


def _extraction(document_id: str, state: str = "complete", notes: str = "") -> DocumentExtraction:
    records = (
        [
            {
                "record_id": "r1",
                "canonical_name": f"Person {document_id}",
                "entity_type": "person",
                "mentions": [
                    {"surface": f"Person {document_id}", "context": "ctx a"},
                    {"surface": f"P. {document_id}", "context": "ctx b"},
                ],
            }
        ]
        if state != "failed"
        else []
    )
    return DocumentExtraction(
        document_id=document_id,
        extraction_state=state,
        notes=notes,
        records=records,
    )


def _write_corpus(path: Path, count: int) -> None:
    with open(path, "w", encoding="utf-8") as handle:
        for index in range(count):
            handle.write(json.dumps({"id": f"doc-{index:03d}", "text": "body"}) + "\n")


def test_breaker_stops_run_and_preserves_completed_work(tmp_path: Path, monkeypatch) -> None:
    corpus = tmp_path / "corpus.jsonl"
    _write_corpus(corpus, 60)
    snapshot = tmp_path / "snap"

    calls = {"n": 0}

    def fake_chunked(
        client,
        count_tokens,
        *,
        model,
        document_id,
        text,
        provider,
        use_response_schema,
        max_chunk_tokens,
        source_header,
    ):
        calls["n"] += 1
        if calls["n"] <= 5:
            return _extraction(document_id)
        return _extraction(
            document_id,
            state="failed",
            notes="HTTPStatusError: Client error '429 Too Many Requests'",
        )

    monkeypatch.setattr(cli, "extract_document_chunked", fake_chunked)
    monkeypatch.setattr(cli, "make_chat_client", lambda args: object())

    code = cli.main(
        [
            "--input",
            str(corpus),
            "--output",
            str(snapshot),
            "--provider",
            "openai-compatible",
            "--model",
            "m",
            "--api-key-env",
            "PATH",  # any set env var satisfies the client check
            "--concurrency",
            "2",
            "--rate-limit-stop",
            "6",
        ]
    )

    assert code == 3  # breaker exit
    rows = [json.loads(line) for line in (snapshot / "extractions.jsonl").read_text().splitlines()]
    assert len(rows) == 5  # completed work persisted despite the stop
    # The breaker stopped the run long before the 60-doc corpus was consumed.
    assert calls["n"] < 40


def test_resume_skips_persisted_and_retries_failures(tmp_path: Path, monkeypatch) -> None:
    corpus = tmp_path / "corpus.jsonl"
    _write_corpus(corpus, 8)
    snapshot = tmp_path / "snap"

    attempts: list[str] = []

    def first_run(client, count_tokens, *, document_id, **kw):
        attempts.append(document_id)
        if document_id in ("doc-000", "doc-001", "doc-002"):
            return _extraction(document_id)
        return _extraction(document_id, state="failed", notes="429 Too Many Requests")

    monkeypatch.setattr(cli, "extract_document_chunked", first_run)
    monkeypatch.setattr(cli, "make_chat_client", lambda args: object())
    cli.main(
        [
            "--input",
            str(corpus),
            "--output",
            str(snapshot),
            "--provider",
            "openai-compatible",
            "--model",
            "m",
            "--api-key-env",
            "PATH",
            "--concurrency",
            "1",
            "--rate-limit-stop",
            "100",
        ]
    )

    second_attempts: list[str] = []

    def second_run(client, count_tokens, *, document_id, **kw):
        second_attempts.append(document_id)
        return _extraction(document_id)

    monkeypatch.setattr(cli, "extract_document_chunked", second_run)
    code = cli.main(
        [
            "--input",
            str(corpus),
            "--output",
            str(snapshot),
            "--provider",
            "openai-compatible",
            "--model",
            "m",
            "--api-key-env",
            "PATH",
            "--concurrency",
            "1",
        ]
    )

    assert code == 0
    assert "doc-000" not in second_attempts  # persisted successes skipped
    assert "doc-003" in second_attempts  # prior failures retried
    rows = [json.loads(line) for line in (snapshot / "extractions.jsonl").read_text().splitlines()]
    assert len(rows) == 8  # full corpus extracted across the two runs
