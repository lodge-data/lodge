"""Bootstrap gold annotations for foundry evaluation from a teacher LLM.

For each sampled document, the teacher reads the ORIGINAL text plus the
extractor's draft records and emits corrected gold annotations in the
exact format ``ontology_foundry_report --gold`` consumes. Rows are
stamped ``review_state: teacher_proposed`` — they become trusted gold
only after a human flips them to ``confirmed``; the report CLI treats
both the same, so curate before quoting numbers.

Example:
    python -m backend.scripts.ontology.ontology_gold_bootstrap \
        --corpus demo-corpus.jsonl --snapshot snapshots/demo-run-001 \
        --output gold/demo-gold.jsonl --sample 50 \
        --provider chatgpt-codex --model gpt-5.5
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from backend.modules.ontology.foundry.datasets import read_jsonl, write_jsonl
from backend.modules.ontology.foundry.records import DocumentExtraction
from backend.scripts.ontology.ontology_llm_provider_cli import (
    add_provider_args,
    make_chat_client,
)

GOLD_PROMPT_VERSION = "gold-v1"


def gold_system_prompt() -> str:
    return (
        "You produce GOLD entity annotations for a document. You are "
        "given the document text and a machine draft; correct the draft "
        "against the text.\n\n"
        "Rules:\n"
        "1. One entry per real-world entity. Collapse all referring "
        "forms (titles, initials, nicknames, role references) into one "
        "entry: the most complete form is `name`, every other form goes "
        "in `aliases`.\n"
        "2. Fix the draft's mistakes: split wrongly-merged entities, "
        "merge wrongly-split ones, add missed entities, drop invented "
        "ones.\n"
        "3. Relations use snake_case predicates and the `name` values "
        "of your entries as endpoints. Only relations the text asserts.\n\n"
        'Respond with one JSON object: {"entities": [{"name", "aliases", '
        '"type"}], "relations": [{"subject_name", "predicate", '
        '"object_name"}]}. No prose outside the JSON.'
    )


def _strip_fences(text: str) -> str:
    text = text.strip()
    if text.startswith("```"):
        first_newline = text.find("\n")
        text = text[first_newline + 1 :] if first_newline != -1 else text
        if text.rstrip().endswith("```"):
            text = text.rstrip()[:-3]
    return text


def bootstrap_gold_rows(
    client,
    *,
    model: str,
    provider: str,
    documents: list[dict],
    extractions_by_id: dict[str, DocumentExtraction],
    max_text_chars: int = 30_000,
    output_path: Path | None = None,
    failure_stop: int = 12,
) -> tuple[list[dict], int]:
    """Teacher-annotate documents; appends each row to ``output_path`` as
    it completes (a killed run keeps everything; resume skips existing
    ids), and stops after ``failure_stop`` consecutive failures instead of
    burning the rest of the sample on a dead or rate-limited provider."""

    rows: list[dict] = []
    failures = 0
    consecutive_failures = 0
    handle = (
        open(output_path, "a", encoding="utf-8") if output_path is not None else None
    )
    for document in documents:
        document_id = str(document["id"])
        extraction = extractions_by_id.get(document_id)
        draft = (
            [
                {
                    "name": record.canonical_name,
                    "aliases": record.aliases,
                    "type": record.entity_type,
                }
                for record in extraction.records
            ]
            if extraction
            else []
        )
        try:
            response = client.chat.completions.create(
                model=model,
                messages=[
                    {"role": "system", "content": gold_system_prompt()},
                    {
                        "role": "user",
                        "content": (
                            f"Document id: {document_id}\n"
                            f"Machine draft: {json.dumps(draft, sort_keys=True)}\n"
                            "---\n"
                            + str(document.get("text", ""))[:max_text_chars]
                        ),
                    },
                ],
                max_tokens=4096,
            )
            payload = json.loads(
                _strip_fences(response.choices[0].message.content or "")
            )
            entities = payload.get("entities")
            if not isinstance(entities, list):
                raise ValueError("gold response missing entities list")
            row = {
                "document_id": document_id,
                "entities": entities,
                "relations": payload.get("relations") or [],
                "review_state": "teacher_proposed",
                "teacher": {
                    "provider": provider,
                    "model": model,
                    "prompt_version": GOLD_PROMPT_VERSION,
                },
            }
            rows.append(row)
            consecutive_failures = 0
            if handle is not None:
                handle.write(json.dumps(row, sort_keys=True) + "\n")
                handle.flush()
        except Exception as exc:  # skip the document; gold must stay clean
            failures += 1
            consecutive_failures += 1
            print(
                f"gold bootstrap failed for {document_id}: "
                f"{type(exc).__name__}: {exc}"[:300],
                file=sys.stderr,
            )
            if consecutive_failures >= failure_stop:
                print(
                    f"gold bootstrap: {consecutive_failures} consecutive "
                    "failures; stopping (completed rows are on disk; rerun "
                    "resumes by document id)",
                    file=sys.stderr,
                )
                break
    if handle is not None:
        handle.close()
    return rows, failures


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--corpus", required=True, help="JSONL of {id, text}")
    parser.add_argument("--snapshot", required=True, help="Extraction snapshot dir")
    parser.add_argument("--output", required=True)
    parser.add_argument("--sample", type=int, default=50)
    add_provider_args(parser)
    args = parser.parse_args(sys.argv[1:] if argv is None else argv)

    extractions_by_id = {
        str(row["document_id"]): DocumentExtraction.model_validate(row)
        for row in read_jsonl(Path(args.snapshot) / "extractions.jsonl")
    }
    output_path = Path(args.output)
    done_ids = (
        {str(row.get("document_id", "")) for row in read_jsonl(output_path)}
        if output_path.exists()
        else set()
    )
    documents = [
        row
        for row in read_jsonl(Path(args.corpus))
        if str(row.get("id", "")) in extractions_by_id
        and str(row.get("id", "")) not in done_ids
    ][: args.sample]

    client = make_chat_client(args)
    rows, failures = bootstrap_gold_rows(
        client,
        model=args.model,
        provider=args.provider,
        documents=documents,
        extractions_by_id=extractions_by_id,
        output_path=output_path,
    )
    # Rewrite-with-hash over the accumulated file so the manifest-style
    # (count, sha) stays accurate across resumed runs.
    all_rows = list(read_jsonl(output_path)) if output_path.exists() else rows
    count, sha = write_jsonl(output_path, iter(all_rows))
    print(json.dumps({"rows": count, "failed": failures, "sha256": sha}))
    return 0 if count or not documents else 1


if __name__ == "__main__":
    raise SystemExit(main())
