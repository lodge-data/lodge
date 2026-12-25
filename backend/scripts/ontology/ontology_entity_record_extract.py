"""Extract entity records from a document corpus into a foundry snapshot.

Input: JSONL of {"id": ..., "text": ...} documents.
Output: a snapshot directory containing extractions.jsonl (one
DocumentExtraction per document), coref_pairs.jsonl (contrastive training
pairs), failures.jsonl, and a manifest with hashes and provenance.

Providers:
  --provider chatgpt-codex          reuse the local Codex CLI login
  --provider openai-compatible      any OpenAI-style endpoint
                                    (--base-url + --api-key-env), which
                                    covers OpenAI, vLLM-served in-house
                                    models, and compatible gateways

Resumable: documents whose ids already appear in extractions.jsonl are
skipped, so an interrupted corpus run continues where it left off.
"""

from __future__ import annotations

import argparse
import json
import sys
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from pathlib import Path
from typing import Any

from backend.modules.ontology.foundry.chunked_extractor import (
    extract_document_chunked,
)
from backend.modules.ontology.foundry.chunking import (
    DEFAULT_MAX_CHUNK_TOKENS,
    word_count_token_estimate,
)
from backend.modules.ontology.foundry.coref_pairs import coref_pairs_for_extraction
from backend.modules.ontology.foundry.datasets import (
    read_jsonl,
    write_jsonl,
    write_snapshot_manifest,
)
from backend.modules.ontology.foundry.records import (
    ENTITY_RECORD_PROMPT_VERSION,
    DocumentExtraction,
    format_source_header,
)
from backend.scripts.ontology.ontology_llm_provider_cli import (
    add_provider_args,
    make_chat_client,
)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(sys.argv[1:] if argv is None else argv)
    snapshot_dir = Path(args.output)
    snapshot_dir.mkdir(parents=True, exist_ok=True)
    extractions_path = snapshot_dir / "extractions.jsonl"
    done_ids = _already_extracted_ids(extractions_path)

    documents = [
        row
        for row in read_jsonl(Path(args.input))
        if str(row.get("id", "")) and str(row.get("id")) not in done_ids
    ]
    if args.limit:
        documents = documents[: args.limit]
    print(
        f"documents: {len(documents)} to extract ({len(done_ids)} already done), "
        f"provider={args.provider} model={args.model} "
        f"prompt={ENTITY_RECORD_PROMPT_VERSION}",
        file=sys.stderr,
    )

    client = make_chat_client(args)

    count_tokens = word_count_token_estimate

    def run(row: dict[str, Any]) -> DocumentExtraction:
        return extract_document_chunked(
            client,
            count_tokens,
            model=args.model,
            document_id=str(row["id"]),
            text=str(row.get("text", "")),
            provider=args.provider,
            use_response_schema=args.response_schema,
            max_chunk_tokens=args.max_chunk_tokens,
            source_header=format_source_header(
                row.get("title"), row.get("url") or row.get("source_url")
            ),
        )

    # Results append to the snapshot as they complete (a window-killed or
    # crashed run loses nothing), and a circuit breaker stops the run after
    # a streak of rate-limit failures instead of churning 429s through the
    # rest of the corpus -- rolling quota-window harvesting depends on both.
    succeeded_count = 0
    failed_count = 0
    rate_limited_streak = 0
    tripped = False
    failures_path = snapshot_dir / "failures.jsonl"
    failures_path.unlink(missing_ok=True)  # stale failures are retried anyway
    with (
        open(extractions_path, "a", encoding="utf-8") as extractions_file,
        open(failures_path, "a", encoding="utf-8") as failures_file,
        ThreadPoolExecutor(max_workers=args.concurrency) as pool,
    ):
        pending = {
            pool.submit(run, row) for row in documents[: args.concurrency * 4]
        }
        queued = iter(documents[args.concurrency * 4 :])
        index = 0
        while pending:
            finished, pending = wait(pending, return_when=FIRST_COMPLETED)
            for future in finished:
                extraction = future.result()
                index += 1
                if extraction.extraction_state == "failed":
                    failed_count += 1
                    failures_file.write(
                        json.dumps(extraction.model_dump(), sort_keys=True) + "\n"
                    )
                    failures_file.flush()
                    if _is_rate_limited(extraction):
                        rate_limited_streak += 1
                    else:
                        rate_limited_streak = 0
                else:
                    succeeded_count += 1
                    rate_limited_streak = 0
                    extractions_file.write(
                        json.dumps(extraction.model_dump(), sort_keys=True) + "\n"
                    )
                    extractions_file.flush()
                if index % args.progress_every == 0:
                    print(
                        f"extracted {index}/{len(documents)} (failed: {failed_count})",
                        file=sys.stderr,
                    )
            if rate_limited_streak >= args.rate_limit_stop:
                tripped = True
                print(
                    f"rate-limit circuit breaker: {rate_limited_streak} consecutive "
                    "rate-limited documents; stopping this window (completed work "
                    "is already on disk; failed documents retry on resume)",
                    file=sys.stderr,
                )
                for future in pending:
                    future.cancel()
                break
            if not tripped:
                for row in queued:
                    pending.add(pool.submit(run, row))
                    if len(pending) >= args.concurrency * 4:
                        break

    all_succeeded = [
        DocumentExtraction.model_validate(row) for row in read_jsonl(extractions_path)
    ]
    files: dict[str, tuple[int, str]] = {}
    files["extractions.jsonl"] = (
        len(all_succeeded),
        _sha256_of(extractions_path),
    )
    files["coref_pairs.jsonl"] = write_jsonl(
        snapshot_dir / "coref_pairs.jsonl",
        (
            pair
            for extraction in all_succeeded
            for pair in coref_pairs_for_extraction(extraction)
        ),
    )
    files["failures.jsonl"] = (failed_count, _sha256_of(failures_path))
    manifest = write_snapshot_manifest(
        snapshot_dir,
        files=files,
        prompt_version=ENTITY_RECORD_PROMPT_VERSION,
        provenance={
            "provider": args.provider,
            "model": args.model,
            "input": str(Path(args.input).resolve()),
            "response_schema": args.response_schema,
        },
    )
    print(
        f"snapshot: {snapshot_dir} extractions={files['extractions.jsonl'][0]} "
        f"pairs={files['coref_pairs.jsonl'][0]} failures={files['failures.jsonl'][0]}"
        + (" (rate-limit breaker tripped)" if tripped else ""),
        file=sys.stderr,
    )
    if tripped:
        return 3
    return 0 if manifest and not (failed_count and not succeeded_count) else 1


def _is_rate_limited(extraction: DocumentExtraction) -> bool:
    notes = extraction.notes or ""
    return "429" in notes or "Too Many Requests" in notes


def _sha256_of(path: Path) -> str:
    import hashlib

    if not path.exists():
        return hashlib.sha256(b"").hexdigest()
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _already_extracted_ids(path: Path) -> set[str]:
    if not path.exists():
        return set()
    return {str(row.get("document_id", "")) for row in read_jsonl(path)}


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True, help="JSONL of {id, text} rows")
    parser.add_argument("--output", required=True, help="Snapshot directory")
    add_provider_args(parser)
    parser.add_argument("--concurrency", type=int, default=4)
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument(
        "--max-chunk-tokens",
        type=int,
        default=DEFAULT_MAX_CHUNK_TOKENS,
        help="Chunk documents exceeding this token budget before extraction.",
    )
    parser.add_argument("--max-document-chars", type=int, default=60_000)
    parser.add_argument("--progress-every", type=int, default=25)
    parser.add_argument(
        "--rate-limit-stop",
        type=int,
        default=12,
        help=(
            "Stop the run after this many consecutive rate-limited documents "
            "(quota window exhausted); completed work is already on disk and "
            "failed documents retry on resume."
        ),
    )
    parser.add_argument(
        "--response-schema",
        action="store_true",
        help="Send a JSON-schema response_format (for providers that support it).",
    )
    return parser.parse_args(argv)


if __name__ == "__main__":
    raise SystemExit(main())
