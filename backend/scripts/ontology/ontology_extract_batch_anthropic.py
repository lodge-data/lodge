"""Bulk entity-record extraction via the Anthropic Message Batches API.

This is the product path for bulk extraction: the dev/local path runs a
corpus through the operator's own compute (``ontology_entity_record_extract``
with the chatgpt-codex provider), while the product submits the same
``er-v1`` extraction contract to the Anthropic Batch API at 50% of list
price, with the shared system prompt prompt-cached across the batch.

Output is the SAME foundry snapshot as the dev path (extractions.jsonl,
coref_pairs.jsonl, failures.jsonl, manifest), so a batch-extracted corpus
feeds the foundry and the quality loop identically.

Requires the ``anthropic`` SDK (not a core backend dependency):
    uv run --no-project --with-requirements backend/requirements.txt \
        --with anthropic python -m backend.scripts.ontology.ontology_extract_batch_anthropic \
        --input corpus.jsonl --output snapshots/batch-001 --model claude-haiku-4-5

``--model`` is required: bulk-extraction model choice is a cost decision
the operator makes explicitly (claude-haiku-4-5 is the cheapest; sonnet/
opus for harder corpora).
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

from backend.modules.ontology.foundry.coref_pairs import coref_pairs_for_extraction
from backend.modules.ontology.foundry.datasets import (
    read_jsonl,
    write_jsonl,
    write_snapshot_manifest,
)
from backend.modules.ontology.foundry.records import (
    ENTITY_RECORD_PROMPT_VERSION,
    DocumentExtraction,
    entity_record_system_prompt,
    format_extraction_user_message,
    format_source_header,
    parse_extraction_response,
)

DEFAULT_MAX_DOCUMENT_CHARS = 60_000
DEFAULT_MAX_OUTPUT_TOKENS = 4_096
MAX_BATCH_REQUESTS = 100_000  # Anthropic batch ceiling


def build_request_params(
    document: dict,
    *,
    model: str,
    max_document_chars: int,
    max_output_tokens: int,
) -> dict[str, Any]:
    """Build the params for one batch request (pure; no SDK import).

    The system prompt is a cached block so every request in the batch
    after the first reads it from cache (~0.1x), which is the dominant
    cost lever for bulk extraction.
    """

    text = str(document.get("text", ""))
    if len(text) > max_document_chars:
        raise ValueError(
            f"document {document['id']} has {len(text)} characters; "
            f"max-document-chars is {max_document_chars}"
        )
    # Corpus exports write the provenance URL under "url"; accept the model
    # field name too.
    header = format_source_header(
        document.get("title"),
        document.get("url") or document.get("source_url"),
    )
    user = format_extraction_user_message(str(document["id"]), text, source_header=header)
    return {
        "model": model,
        "max_tokens": max_output_tokens,
        "system": [
            {
                "type": "text",
                "text": entity_record_system_prompt(),
                "cache_control": {"type": "ephemeral"},
            }
        ],
        "messages": [{"role": "user", "content": user}],
    }


def parse_batch_result(
    custom_id: str,
    result: Any,
    *,
    extractor: dict[str, str],
) -> DocumentExtraction:
    """Turn one batch result into a DocumentExtraction (success or failure)."""

    result_type = getattr(result, "type", None)
    if result_type != "succeeded":
        return DocumentExtraction(
            document_id=custom_id,
            extraction_state="failed",
            extractor=extractor,
            notes=f"batch result {result_type}",
        )
    message = result.message
    text = next(
        (block.text for block in message.content if getattr(block, "type", None) == "text"),
        "",
    )
    try:
        return parse_extraction_response(text, document_id=custom_id, extractor=extractor)
    except ValueError as exc:
        return DocumentExtraction(
            document_id=custom_id,
            extraction_state="failed",
            extractor=extractor,
            notes=f"parse error: {exc}"[:500],
        )


def submit_and_collect(
    client: Any,
    documents: list[dict],
    *,
    model: str,
    max_document_chars: int,
    max_output_tokens: int,
    poll_seconds: int,
    snapshot_dir: Path,
    resume_batch_id: str | None = None,
) -> list[DocumentExtraction]:
    """Submit a batch (or attach to an existing one), poll, parse results.

    The batch id persists to ``batch_id.txt`` in the snapshot directory the
    moment the batch is created: a submitted batch is money already spent
    server-side, so a died poller must re-attach (``--resume-batch-id``)
    rather than re-submit. Submitting while an unfinished id file exists is
    refused for the same reason.
    """

    batch_id_path = snapshot_dir / "batch_id.txt"
    if resume_batch_id is None:
        if batch_id_path.exists():
            raise SystemExit(
                f"batch id file {batch_id_path} exists from a previous "
                "submission; pass --resume-batch-id "
                f"{batch_id_path.read_text().strip()} to re-attach instead "
                "of paying for a duplicate batch"
            )
        from anthropic.types.message_create_params import (
            MessageCreateParamsNonStreaming,
        )
        from anthropic.types.messages.batch_create_params import Request

        requests = [
            Request(
                custom_id=str(doc["id"]),
                params=MessageCreateParamsNonStreaming(
                    **build_request_params(
                        doc,
                        model=model,
                        max_document_chars=max_document_chars,
                        max_output_tokens=max_output_tokens,
                    )
                ),
            )
            for doc in documents
        ]
        batch = client.messages.batches.create(requests=requests)
        snapshot_dir.mkdir(parents=True, exist_ok=True)
        batch_id_path.write_text(batch.id + "\n")
        print(
            f"submitted batch {batch.id} ({len(requests)} requests); id "
            f"persisted to {batch_id_path}",
            file=sys.stderr,
        )
        batch_id = batch.id
    else:
        batch_id = resume_batch_id
        print(f"re-attaching to batch {batch_id}", file=sys.stderr)
    while True:
        batch = client.messages.batches.retrieve(batch_id)
        if batch.processing_status == "ended":
            break
        print(f"  status: {batch.processing_status}", file=sys.stderr)
        time.sleep(poll_seconds)

    extractor = {
        "provider": "anthropic-batch",
        "model": model,
        "prompt_version": ENTITY_RECORD_PROMPT_VERSION,
    }
    extractions = []
    for result in client.messages.batches.results(batch_id):
        extractions.append(parse_batch_result(result.custom_id, result.result, extractor=extractor))
    return extractions


def write_snapshot(snapshot_dir: Path, extractions: list[DocumentExtraction]) -> dict:
    succeeded = [e for e in extractions if e.extraction_state != "failed"]
    failed = [e for e in extractions if e.extraction_state == "failed"]
    files = {
        "extractions.jsonl": write_jsonl(
            snapshot_dir / "extractions.jsonl", (e.model_dump() for e in succeeded)
        ),
        "coref_pairs.jsonl": write_jsonl(
            snapshot_dir / "coref_pairs.jsonl",
            (pair for e in succeeded for pair in coref_pairs_for_extraction(e)),
        ),
        "failures.jsonl": write_jsonl(
            snapshot_dir / "failures.jsonl", (e.model_dump() for e in failed)
        ),
    }
    return write_snapshot_manifest(
        snapshot_dir,
        files=files,
        prompt_version=ENTITY_RECORD_PROMPT_VERSION,
        provenance={"provider": "anthropic-batch"},
    )


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(sys.argv[1:] if argv is None else argv)
    import anthropic

    documents = [row for row in read_jsonl(Path(args.input)) if str(row.get("id", ""))]
    if args.limit:
        documents = documents[: args.limit]
    if len(documents) > MAX_BATCH_REQUESTS:
        print(
            f"corpus has {len(documents)} docs; batch ceiling is "
            f"{MAX_BATCH_REQUESTS}. Split the corpus and run per shard.",
            file=sys.stderr,
        )
        return 2

    client = anthropic.Anthropic()
    extractions = submit_and_collect(
        client,
        documents,
        model=args.model,
        max_document_chars=args.max_document_chars,
        max_output_tokens=args.max_output_tokens,
        poll_seconds=args.poll_seconds,
        snapshot_dir=Path(args.output),
        resume_batch_id=args.resume_batch_id,
    )
    manifest = write_snapshot(Path(args.output), extractions)
    failures = manifest["files"]["failures.jsonl"]["rows"]
    print(
        json.dumps(
            {
                "snapshot": args.output,
                "extractions": manifest["files"]["extractions.jsonl"]["rows"],
                "failures": failures,
            }
        )
    )
    return 0


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True, help="JSONL of {id, text} rows")
    parser.add_argument("--output", required=True, help="Snapshot directory")
    parser.add_argument(
        "--model",
        required=True,
        help="Anthropic model id (bulk-extraction cost is your choice)",
    )
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--max-document-chars", type=int, default=DEFAULT_MAX_DOCUMENT_CHARS)
    parser.add_argument("--max-output-tokens", type=int, default=DEFAULT_MAX_OUTPUT_TOKENS)
    parser.add_argument("--poll-seconds", type=int, default=60)
    parser.add_argument(
        "--resume-batch-id",
        default=None,
        help="Re-attach to an already-submitted batch instead of paying again.",
    )
    return parser.parse_args(argv)


if __name__ == "__main__":
    raise SystemExit(main())
