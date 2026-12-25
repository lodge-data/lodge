"""Corpus exporter: blob preference, thin-page filter, resume."""

from __future__ import annotations

import json
from pathlib import Path

from backend.scripts.ontology.ontology_corpus_export import export_corpus


class _FakeS3:
    """Minimal list_objects_v2 paginator + get_object over a key->bytes dict."""

    def __init__(self, objects: dict[str, bytes]):
        self._objects = objects

    def get_paginator(self, name: str):
        assert name == "list_objects_v2"
        objects = self._objects

        class _Paginator:
            def paginate(self, *, Bucket: str, Prefix: str):
                contents = [{"Key": key} for key in sorted(objects) if key.startswith(Prefix)]
                yield {"Contents": contents}

        return _Paginator()

    def get_object(self, *, Bucket: str, Key: str):
        class _Body:
            def __init__(self, data: bytes):
                self._data = data

            def read(self) -> bytes:
                return self._data

        return {"Body": _Body(self._objects[Key])}


def _corpus_objects() -> dict[str, bytes]:
    base = "web-corpus/proj/corp/fetches"
    rich = ("A long enough markdown page about Dr. Mark Millbrook. " * 20).encode()
    import json as _json

    meta = _json.dumps(
        {"source_url": "https://example.com/omeara", "title": "O'Meara Game Log"}
    ).encode()
    return {
        f"{base}/fetch-1/content.md": rich,
        f"{base}/fetch-1/text.txt": b"short",
        f"{base}/fetch-1/raw.bin": b"x" * 10,
        f"{base}/fetch-1/structured.json": meta,
        f"{base}/fetch-2/content.md": b"too thin",
        f"{base}/fetch-3/text.txt": rich,  # no content.md, no sidecar -> fallback
    }


def test_export_prefers_markdown_filters_thin_and_resumes(tmp_path: Path) -> None:
    output = tmp_path / "corpus.jsonl"
    s3 = _FakeS3(_corpus_objects())

    counts = export_corpus(
        s3,
        bucket="b",
        prefix="web-corpus/",
        output_path=output,
        min_chars=100,
        limit=0,
        concurrency=2,
    )

    rows = [json.loads(line) for line in output.read_text().splitlines()]
    assert counts["exported"] == 2
    assert counts["skipped_thin"] == 1
    assert {row["id"] for row in rows} == {"fetch-1", "fetch-3"}
    assert all(row["chars"] >= 100 for row in rows)

    # Resume: second run exports nothing new and does not duplicate rows.
    counts = export_corpus(
        s3,
        bucket="b",
        prefix="web-corpus/",
        output_path=output,
        min_chars=100,
        limit=0,
        concurrency=2,
    )
    assert counts["exported"] == 0
    assert counts["skipped_done"] == 2
    assert len(output.read_text().splitlines()) == 2


def test_limit_counts_exported_rows_not_pending_keys(tmp_path: Path) -> None:
    """A thin-heavy corpus must still fill the requested limit: the limit
    is checked against rows actually exported, so interleaved thin pages
    (which export nothing) do not make the run stop short."""

    base = "web-corpus/proj/corp/fetches"
    rich = ("Substantial page text about a named person. " * 10).encode()
    objects: dict[str, bytes] = {}
    for index in range(12):
        body = b"thin" if index % 2 else rich  # half the corpus is thin
        objects[f"{base}/fetch-{index:02d}/content.md"] = body

    output = tmp_path / "corpus.jsonl"
    counts = export_corpus(
        _FakeS3(objects),
        bucket="b",
        prefix="web-corpus/",
        output_path=output,
        min_chars=100,
        limit=4,
        concurrency=2,
    )

    assert counts["exported"] == 4  # not 2: thin keys must not count
    rows = [json.loads(line) for line in output.read_text().splitlines()]
    assert len(rows) == 4


def test_min_chars_zero_keeps_short_entity_dense_pages(tmp_path: Path) -> None:
    """Default exports everything: short pages (directory entries, news
    stubs) are often the most entity-dense docs in a crawl."""

    base = "web-corpus/proj/corp/fetches"
    objects = {
        f"{base}/fetch-1/content.md": b"Kentucky lineman Ned Stroud dies at 20",
    }

    output = tmp_path / "corpus.jsonl"
    counts = export_corpus(
        _FakeS3(objects),
        bucket="b",
        prefix="web-corpus/",
        output_path=output,
        min_chars=0,
        limit=0,
        concurrency=2,
    )

    assert counts["exported"] == 1
    assert counts["skipped_thin"] == 0


def test_export_carries_source_provenance_when_sidecar_exists(tmp_path: Path) -> None:
    output = tmp_path / "corpus.jsonl"
    export_corpus(
        _FakeS3(_corpus_objects()),
        bucket="b",
        prefix="web-corpus/",
        output_path=output,
        min_chars=100,
        limit=0,
        concurrency=2,
    )
    rows = {json.loads(line)["id"]: json.loads(line) for line in output.read_text().splitlines()}
    assert rows["fetch-1"]["url"] == "https://example.com/omeara"
    assert rows["fetch-1"]["title"] == "O'Meara Game Log"
    assert "url" not in rows["fetch-3"]  # no sidecar -> no fabricated provenance
