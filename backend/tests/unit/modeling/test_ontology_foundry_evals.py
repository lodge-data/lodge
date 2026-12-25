"""Foundry quality evals: statistics, gold matching, report CLI."""

from __future__ import annotations

import json
from pathlib import Path

from backend.modules.ontology.foundry.coref_pairs import coref_pairs_for_extraction
from backend.modules.ontology.foundry.datasets import (
    write_jsonl,
    write_snapshot_manifest,
)
from backend.modules.ontology.foundry.evals import (
    evaluate_against_gold,
    normalize_name,
    snapshot_statistics,
)
from backend.modules.ontology.foundry.records import DocumentExtraction
from backend.scripts.ontology.ontology_foundry_report import REPORT_NAME, build_report


def _extraction(records: list[dict], relations: list[dict] | None = None) -> DocumentExtraction:
    return DocumentExtraction.model_validate(
        {
            "document_id": "doc-1",
            "extraction_state": "complete",
            "records": records,
            "relations": relations or [],
            "extractor": {"provider": "test", "model": "fake"},
        }
    )


_CONSOLIDATED = [
    {
        "record_id": "r1",
        "canonical_name": "Mark Millbrook, M.D.",
        "entity_type": "person",
        "aliases": ["Dr. Mark", "Dr. M"],
        "same_as": [
            {"name": "Dr. M", "basis": "The document identifies Dr. M as Mark Millbrook, M.D."}
        ],
        "mentions": [
            {"surface": "Dr. M", "context": "Dr. M testified"},
            {"surface": "Mark Millbrook, M.D.", "context": "Mark Millbrook, M.D. was retained"},
        ],
    },
    {
        "record_id": "r2",
        "canonical_name": "Acme Health",
        "entity_type": "organization",
        "aliases": [],
        "mentions": [{"surface": "Acme Health", "context": "employed by Acme Health"}],
    },
]

_GOLD = {
    "document_id": "doc-1",
    "entities": [
        {
            "name": "Mark Millbrook",
            "aliases": ["Dr. Mark", "Dr. M", "Mark Millbrook, M.D."],
            "type": "person",
        },
        {"name": "Acme Health", "aliases": [], "type": "organization"},
    ],
    "relations": [
        {
            "subject_name": "Mark Millbrook",
            "predicate": "employed_by",
            "object_name": "Acme Health",
        }
    ],
}


def test_normalize_name_collapses_punctuation_and_case() -> None:
    assert normalize_name("Mark Millbrook, M.D.") == "mark millbrook m d"
    assert normalize_name("  DR.  m ") == "dr m"


def test_gold_eval_scores_consolidated_extraction_perfectly() -> None:
    extraction = _extraction(
        _CONSOLIDATED,
        relations=[
            {
                "subject_record_id": "r1",
                "predicate": "employed_by",
                "object_record_id": "r2",
            }
        ],
    )

    result = evaluate_against_gold([extraction], [_GOLD])

    assert result["documents_scored"] == 1
    assert result["entity_recall"] == 1.0
    assert result["alias_recall"] == 1.0
    assert result["consolidation_splits"] == 0
    assert result["relation_recall_loose"] == 1.0
    assert result["relation_recall_exact"] == 1.0


def test_gold_eval_detects_consolidation_split() -> None:
    # The "Dr. M" failure mode: one real person emitted as two records.
    split_records = [
        {
            "record_id": "r1",
            "canonical_name": "Mark Millbrook, M.D.",
            "entity_type": "person",
            "aliases": [],
            "mentions": [],
        },
        {
            "record_id": "r2",
            "canonical_name": "Dr. M",
            "entity_type": "person",
            "aliases": [],
            "mentions": [],
        },
    ]

    result = evaluate_against_gold([_extraction(split_records)], [_GOLD])

    assert result["consolidation_splits"] == 1
    assert result["entity_recall"] == 0.5  # Acme Health is missing entirely
    assert result["relation_recall_loose"] == 0.0


def test_snapshot_statistics_summarize_health() -> None:
    extraction = _extraction(_CONSOLIDATED)
    pairs = list(coref_pairs_for_extraction(extraction))

    stats = snapshot_statistics([extraction], pairs, failures=3)

    assert stats["documents"] == 1
    assert stats["failed_documents"] == 3
    assert stats["records"] == 2
    assert stats["records_per_document"] == 2.0
    assert stats["positive_pairs"] >= 1
    assert stats["positive_pairs_surfaces_differ_ratio"] == 1.0


def test_build_report_end_to_end(tmp_path: Path) -> None:
    extraction = _extraction(_CONSOLIDATED)
    files = {
        "extractions.jsonl": write_jsonl(
            tmp_path / "extractions.jsonl", iter([extraction.model_dump()])
        ),
        "coref_pairs.jsonl": write_jsonl(
            tmp_path / "coref_pairs.jsonl",
            coref_pairs_for_extraction(extraction),
        ),
        "failures.jsonl": write_jsonl(tmp_path / "failures.jsonl", iter([])),
    }
    write_snapshot_manifest(
        tmp_path,
        files=files,
        prompt_version="er-v1",
        provenance={"provider": "test", "model": "fake"},
    )
    gold_path = tmp_path / "gold.jsonl"
    write_jsonl(gold_path, iter([_GOLD]))

    report = build_report(tmp_path, gold_path)

    assert report["prompt_version"] == "er-v1"
    assert report["statistics"]["documents"] == 1
    assert report["gold"]["entity_recall"] == 1.0
    # CLI writes the report next to the manifest.
    from backend.scripts.ontology.ontology_foundry_report import main

    assert main(["--snapshot", str(tmp_path), "--gold", str(gold_path)]) == 0
    written = json.loads((tmp_path / REPORT_NAME).read_text())
    assert written["gold"]["alias_recall"] == 1.0
