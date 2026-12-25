"""Produce a quality report for a foundry snapshot.

Always computes snapshot statistics; with ``--gold`` also evaluates the
extractions against gold annotations. Writes ``quality_report.json``
into the snapshot directory (next to the manifest) and prints it, so
every snapshot carries its own measured quality and reports stay
comparable across extraction generations.

Example:
    python -m backend.scripts.ontology.ontology_foundry_report \
        --snapshot snapshots/demo-run-001 --gold gold/demo-gold.jsonl
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

from backend.modules.ontology.foundry.datasets import read_jsonl, verify_snapshot
from backend.modules.ontology.foundry.evals import (
    evaluate_against_gold,
    snapshot_statistics,
)
from backend.modules.ontology.foundry.records import DocumentExtraction

REPORT_NAME = "quality_report.json"


def build_report(snapshot_dir: Path, gold_path: Path | None) -> dict:
    manifest = verify_snapshot(snapshot_dir)
    extractions = [
        DocumentExtraction.model_validate(row)
        for row in read_jsonl(snapshot_dir / "extractions.jsonl")
    ]
    failures = manifest["files"].get("failures.jsonl", {}).get("rows", 0)
    report = {
        "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "snapshot": str(snapshot_dir),
        "prompt_version": manifest["prompt_version"],
        "provenance": manifest["provenance"],
        "statistics": snapshot_statistics(
            extractions,
            read_jsonl(snapshot_dir / "coref_pairs.jsonl"),
            failures,
        ),
    }
    if gold_path is not None:
        report["gold"] = {
            "path": str(gold_path),
            **evaluate_against_gold(extractions, read_jsonl(gold_path)),
        }
    return report


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(sys.argv[1:] if argv is None else argv)
    snapshot_dir = Path(args.snapshot)
    report = build_report(snapshot_dir, Path(args.gold) if args.gold else None)
    (snapshot_dir / REPORT_NAME).write_text(
        json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", required=True, help="Snapshot directory")
    parser.add_argument("--gold", default=None, help="Gold annotations JSONL")
    return parser.parse_args(argv)


if __name__ == "__main__":
    raise SystemExit(main())
