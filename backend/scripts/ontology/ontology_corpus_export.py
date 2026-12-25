"""Export a web-corpus blob store into extraction-ready {id, text} JSONL.

Reads the Lodge object-storage layout
``web-corpus/{project}/{corpus}/fetches/{fetch_id}/content.md`` from an
S3 bucket (or any prefix of it) and writes one JSONL row per fetch for
``ontology_entity_record_extract``. ``--min-chars`` optionally skips pages whose
extracted text is shorter than the floor; the default is 0 (no
filtering) because short pages are frequently entity-dense
(directory entries, contact cards, news stubs).

Resumable: fetch ids already present in the output file are skipped.

Example:
    AWS_PROFILE=lodge-dev python -m backend.scripts.ontology.ontology_corpus_export \
        --bucket lodge-web-corpus-raw-20260608-mark \
        --output corpus.jsonl --min-chars 400
"""

from __future__ import annotations

import argparse
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Iterator

CONTENT_BLOB = "content.md"
FALLBACK_BLOB = "text.txt"


def export_corpus(
    s3_client: Any,
    *,
    bucket: str,
    prefix: str,
    output_path: Path,
    min_chars: int,
    limit: int,
    concurrency: int,
    progress_every: int = 500,
) -> dict[str, int]:
    """Stream fetch content blobs into JSONL; returns summary counts."""

    done_ids = _already_exported_ids(output_path)
    counts = {"listed": 0, "skipped_done": 0, "skipped_thin": 0, "exported": 0}
    output_path.parent.mkdir(parents=True, exist_ok=True)

    def fetch_text(key: str) -> tuple[str, str, dict]:
        fetch_id = key.rsplit("/", 2)[-2]
        body = s3_client.get_object(Bucket=bucket, Key=key)["Body"].read()
        # structured.json carries crawl provenance (source_url, title);
        # tolerate its absence so older layouts still export.
        provenance: dict = {}
        meta_key = key.rsplit("/", 1)[0] + "/structured.json"
        try:
            raw = s3_client.get_object(Bucket=bucket, Key=meta_key)["Body"].read()
            meta = json.loads(raw)
            if isinstance(meta, dict):
                provenance = {
                    k: str(meta[v])[:1000]
                    for k, v in (("url", "source_url"), ("title", "title"))
                    if isinstance(meta.get(v), str) and meta.get(v)
                }
        except Exception:  # noqa: BLE001 -- missing/invalid sidecar is fine
            provenance = {}
        return fetch_id, body.decode("utf-8", errors="replace"), provenance

    with (
        open(output_path, "a", encoding="utf-8") as handle,
        ThreadPoolExecutor(max_workers=concurrency) as pool,
    ):
        batch: list[str] = []

        def flush(keys: list[str]) -> None:
            for fetch_id, text, provenance in pool.map(fetch_text, keys):
                if len(text.strip()) < min_chars:
                    counts["skipped_thin"] += 1
                    continue
                handle.write(
                    json.dumps(
                        {"id": fetch_id, "text": text, "chars": len(text), **provenance},
                        ensure_ascii=False,
                        sort_keys=True,
                    )
                    + "\n"
                )
                counts["exported"] += 1

        for key in _iter_content_keys(s3_client, bucket=bucket, prefix=prefix):
            counts["listed"] += 1
            fetch_id = key.rsplit("/", 2)[-2]
            if fetch_id in done_ids:
                counts["skipped_done"] += 1
                continue
            batch.append(key)
            if len(batch) >= concurrency * 4:
                flush(batch)
                batch = []
                # Check the limit against rows actually exported -- counting
                # pending keys undershoots whenever some of them are thin.
                if limit and counts["exported"] >= limit:
                    break
            if counts["listed"] % progress_every == 0:
                print(f"listed {counts['listed']}: {counts}", file=sys.stderr)
        if not limit or counts["exported"] < limit:
            flush(batch)
    return counts


def _iter_content_keys(s3_client: Any, *, bucket: str, prefix: str) -> Iterator[str]:
    """Yield one content key per fetch, preferring content.md over text.txt."""

    paginator = s3_client.get_paginator("list_objects_v2")
    pending: dict[str, dict[str, str]] = {}
    emitted: set[str] = set()
    for page in paginator.paginate(Bucket=bucket, Prefix=prefix):
        for obj in page.get("Contents", []):
            key = obj["Key"]
            name = key.rsplit("/", 1)[-1]
            if name not in (CONTENT_BLOB, FALLBACK_BLOB):
                continue
            fetch_prefix = key.rsplit("/", 1)[0]
            if fetch_prefix in emitted:
                continue
            pending.setdefault(fetch_prefix, {})[name] = key
            blobs = pending[fetch_prefix]
            if CONTENT_BLOB in blobs:
                emitted.add(fetch_prefix)
                yield blobs[CONTENT_BLOB]
                del pending[fetch_prefix]
    for blobs in pending.values():
        if FALLBACK_BLOB in blobs:
            yield blobs[FALLBACK_BLOB]


def _already_exported_ids(path: Path) -> set[str]:
    if not path.exists():
        return set()
    ids: set[str] = set()
    with open(path, encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if line:
                ids.add(str(json.loads(line).get("id", "")))
    return ids


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(sys.argv[1:] if argv is None else argv)
    import boto3

    s3_client = boto3.client("s3", region_name=args.region)
    counts = export_corpus(
        s3_client,
        bucket=args.bucket,
        prefix=args.prefix,
        output_path=Path(args.output),
        min_chars=args.min_chars,
        limit=args.limit,
        concurrency=args.concurrency,
    )
    print(json.dumps(counts))
    return 0


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bucket", required=True)
    parser.add_argument("--prefix", default="web-corpus/")
    parser.add_argument("--output", required=True)
    parser.add_argument("--region", default="us-east-2")
    # Short pages are often the most entity-dense in a crawl (directory
    # entries, contact cards, news stubs), so no thin-filtering by default;
    # pass --min-chars to opt in for corpora known to be full of husks.
    parser.add_argument("--min-chars", type=int, default=0)
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--concurrency", type=int, default=16)
    return parser.parse_args(argv)


if __name__ == "__main__":
    raise SystemExit(main())
