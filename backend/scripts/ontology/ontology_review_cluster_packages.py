"""Export connected review-cluster packages for batched adjudication.

Pair-level review bands are the audit source of truth, but operators and LLM
judges need a compressed work queue. This read-only exporter groups review
candidates into connected components within each entity type and writes one
JSONL row per review cluster.

Example:
    python -m backend.scripts.ontology.ontology_review_cluster_packages \
        --tenant-id <uuid> --project-id <uuid> \
        --output review-clusters.jsonl
"""

from __future__ import annotations

import argparse
import json
import sys
import uuid
from pathlib import Path
from typing import Any

from sqlmodel import Session

from backend.modules.ontology.foundry.datasets import write_jsonl
from backend.modules.ontology.identity_resolution.cluster_packages import (
    build_review_cluster_packages,
)
from backend.scripts.ontology.ontology_cli_db import create_ontology_cli_engine


def export_review_cluster_packages(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID,
    output: Path,
    entity_type_name: str | None = None,
    run_id: uuid.UUID | None = None,
    limit: int = 50000,
    max_pairs_per_cluster: int = 24,
) -> dict[str, Any]:
    result = build_review_cluster_packages(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        entity_type_name=entity_type_name,
        run_id=run_id,
        limit=limit,
        max_pairs_per_cluster=max_pairs_per_cluster,
    )
    rows, sha = write_jsonl(output, result.packages)
    pair_count = sum(int(package["pair_count"]) for package in result.packages)
    by_type: dict[str, dict[str, int]] = {}
    for package in result.packages:
        summary = by_type.setdefault(
            str(package["entity_type_name"]),
            {"packages": 0, "pairs": 0, "largest_pair_count": 0, "largest_entity_count": 0},
        )
        summary["packages"] += 1
        summary["pairs"] += int(package["pair_count"])
        summary["largest_pair_count"] = max(
            summary["largest_pair_count"],
            int(package["pair_count"]),
        )
        summary["largest_entity_count"] = max(
            summary["largest_entity_count"],
            int(package["entity_count"]),
        )
    return {
        "output": str(output),
        "rows": rows,
        "sha256": sha,
        "stats": result.stats,
        "pair_count": pair_count,
        "compression_ratio": round(pair_count / rows, 6) if rows else 0,
        "by_type": dict(sorted(by_type.items())),
    }


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(sys.argv[1:] if argv is None else argv)
    engine = create_ontology_cli_engine()
    with Session(engine) as session:
        payload = export_review_cluster_packages(
            session,
            tenant_id=args.tenant_id,
            project_id=args.project_id,
            output=Path(args.output),
            entity_type_name=args.entity_type_name,
            run_id=args.run_id,
            limit=args.limit,
            max_pairs_per_cluster=args.max_pairs_per_cluster,
        )
    print(json.dumps(payload, indent=2, sort_keys=True))
    return 0


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tenant-id", type=uuid.UUID, required=True)
    parser.add_argument("--project-id", type=uuid.UUID, required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--entity-type-name")
    parser.add_argument("--run-id", type=uuid.UUID)
    parser.add_argument("--limit", type=int, default=50000)
    parser.add_argument("--max-pairs-per-cluster", type=int, default=24)
    return parser.parse_args(argv)


if __name__ == "__main__":
    raise SystemExit(main())
