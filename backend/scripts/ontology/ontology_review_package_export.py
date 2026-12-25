"""Export connected-component identity-resolution review packages."""

from __future__ import annotations

import argparse
import json
import sys
import uuid
from pathlib import Path
from typing import Any

from sqlmodel import Session, col, select

from backend.models.knowledge.identity_resolution import EntityResolutionRun
from backend.modules.ontology.foundry.datasets import write_jsonl
from backend.modules.ontology.identity_resolution.component_packages import (
    build_review_component_packages,
    summarize_component_packages,
)
from backend.scripts.ontology.ontology_cli_db import create_ontology_cli_engine


def export_review_packages(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID,
    output: Path,
    entity_type_name: str | None = None,
    run_id: uuid.UUID | None = None,
    limit: int | None = None,
    max_pairs_per_component: int = 12,
    require_review_count_match: bool = False,
) -> dict[str, Any]:
    source_run = _load_source_run(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        entity_type_name=entity_type_name,
        run_id=run_id,
    )
    effective_entity_type = (
        entity_type_name
        if entity_type_name is not None
        else source_run.entity_type_name
        if source_run is not None
        else None
    )
    result = build_review_component_packages(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        entity_type_name=effective_entity_type,
        run_id=run_id,
        limit=limit,
        max_pairs_per_component=max_pairs_per_component,
    )
    summary = summarize_component_packages(result.packages)
    expected_review_count = _expected_review_count(source_run)
    if require_review_count_match and expected_review_count is None:
        raise ValueError("--require-review-count-match requires a valid --run-id")
    if (
        require_review_count_match
        and expected_review_count is not None
        and summary["pair_count"] != expected_review_count
    ):
        raise ValueError(
            "exported review pair count does not match run counts.review: "
            f"{summary['pair_count']} != {expected_review_count}"
        )
    row_count, sha = write_jsonl(output, result.packages)
    return {
        "entity_type": effective_entity_type,
        "expected_review_count": expected_review_count,
        "matches_review_count": (
            summary["pair_count"] == expected_review_count
            if expected_review_count is not None
            else None
        ),
        "output": str(output),
        "rows": row_count,
        "run_id": str(run_id) if run_id is not None else None,
        "sha256": sha,
        "source_run": _source_run_payload(source_run),
        "stats": result.stats,
        "summary": summary,
    }


def _load_source_run(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID,
    entity_type_name: str | None,
    run_id: uuid.UUID | None,
) -> EntityResolutionRun | None:
    if run_id is None:
        return None
    stmt = (
        select(EntityResolutionRun)
        .where(col(EntityResolutionRun.id) == run_id)
        .where(col(EntityResolutionRun.tenant_id) == tenant_id)
        .where(col(EntityResolutionRun.project_id) == project_id)
    )
    if entity_type_name is not None:
        stmt = stmt.where(col(EntityResolutionRun.entity_type_name) == entity_type_name)
    run = session.exec(stmt).one_or_none()
    if run is None:
        raise ValueError("resolution run is missing or outside the requested tenant/project/type")
    return run


def _expected_review_count(run: EntityResolutionRun | None) -> int | None:
    if run is None:
        return None
    value = (run.counts or {}).get("review")
    return int(value) if value is not None else None


def _source_run_payload(run: EntityResolutionRun | None) -> dict[str, Any] | None:
    if run is None:
        return None
    return {
        "completed_at": run.completed_at.isoformat() if run.completed_at else None,
        "counts": dict(run.counts or {}),
        "engine": run.engine,
        "entity_type_name": run.entity_type_name,
        "id": str(run.id),
        "started_at": run.started_at.isoformat() if run.started_at else None,
        "status": run.status,
    }


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(sys.argv[1:] if argv is None else argv)
    engine = create_ontology_cli_engine()
    with Session(engine) as session:
        payload = export_review_packages(
            session,
            tenant_id=args.tenant_id,
            project_id=args.project_id,
            output=Path(args.output),
            entity_type_name=args.entity_type,
            run_id=args.run_id,
            limit=args.limit,
            max_pairs_per_component=args.max_pairs_per_component,
            require_review_count_match=args.require_review_count_match,
        )
    if args.summary_output:
        summary_path = Path(args.summary_output)
        summary_path.parent.mkdir(parents=True, exist_ok=True)
        summary_path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n")
    print(json.dumps(payload, sort_keys=True))
    return 0


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tenant-id", type=uuid.UUID, required=True)
    parser.add_argument("--project-id", type=uuid.UUID, required=True)
    parser.add_argument("--entity-type", default=None)
    parser.add_argument("--run-id", type=uuid.UUID, default=None)
    parser.add_argument("--output", required=True)
    parser.add_argument("--summary-output", default=None)
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--max-pairs-per-component", type=int, default=12)
    parser.add_argument("--require-review-count-match", action="store_true")
    return parser.parse_args(argv)


if __name__ == "__main__":
    raise SystemExit(main())
