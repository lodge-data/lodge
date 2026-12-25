"""Audit and refresh storage statistics for ontology scale tables."""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any

from sqlalchemy import text
from sqlmodel import Session, create_engine

from backend.config import settings
from backend.modules.ontology.e2e_scale.storage import (
    STORAGE_FOOTPRINT_TABLES,
    reindex_storage_footprint_tables,
    rewrite_storage_footprint_tables,
    storage_footprint,
    storage_health_finding_tables,
    vacuum_analyze_storage_footprint_tables,
)
from backend.modules.ontology.resolution.maintenance.candidate_retention import (
    prune_stale_resolution_candidates as prune_stale_resolution_candidate_rows,
)


def ontology_storage_maintenance_report(
    session: Session,
    *,
    apply: bool,
    table_names: tuple[str, ...],
    reindex: bool = False,
    rewrite: bool = False,
    rewrite_health_findings: bool = False,
    prune_stale_resolution_candidates: bool = False,
) -> dict[str, Any]:
    before = storage_footprint(session)
    rewrite_table_names = _rewrite_table_names(
        before,
        table_names=table_names,
        rewrite=rewrite,
        rewrite_health_findings=rewrite_health_findings,
    )
    stale_candidate_prune = None
    if apply:
        if prune_stale_resolution_candidates:
            stale_candidate_prune = prune_stale_resolution_candidate_rows(session)
            session.commit()
        vacuum_analyze_storage_footprint_tables(session, table_names=table_names)
        if rewrite_table_names:
            rewrite_storage_footprint_tables(session, table_names=rewrite_table_names)
        if reindex:
            reindex_storage_footprint_tables(session, table_names=table_names)
            vacuum_analyze_storage_footprint_tables(session, table_names=table_names)
        after = storage_footprint(session)
    else:
        after = None
        session.rollback()
    return {
        "options": {
            "apply": apply,
            "reindex": reindex,
            "rewrite": rewrite,
            "rewrite_health_findings": rewrite_health_findings,
            "prune_stale_resolution_candidates": prune_stale_resolution_candidates,
            "tables": list(table_names),
            "rewrite_tables": list(rewrite_table_names),
        },
        "stale_candidate_prune": (
            stale_candidate_prune.__dict__ if stale_candidate_prune is not None else None
        ),
        "before": _storage_summary(before),
        "after": _storage_summary(after) if after is not None else None,
    }


def _storage_summary(payload: dict[str, Any]) -> dict[str, Any]:
    return {
        "database_bytes": payload["database_bytes"],
        "database_mib": payload["database_mib"],
        "top_tables": payload["top_tables"],
        "top_indexes": payload["top_indexes"],
        "tables": payload["tables"],
        "candidate_retention": payload.get("candidate_retention", {}),
        "health_findings": payload.get("health_findings", []),
        "maintenance_plan": payload.get("maintenance_plan", {}),
    }


def _rewrite_table_names(
    storage: dict[str, Any],
    *,
    table_names: tuple[str, ...],
    rewrite: bool,
    rewrite_health_findings: bool,
) -> tuple[str, ...]:
    if rewrite and rewrite_health_findings:
        raise ValueError("--rewrite and --rewrite-health-findings are mutually exclusive")
    if rewrite:
        return table_names
    if not rewrite_health_findings:
        return ()
    health_tables = set(storage_health_finding_tables(storage))
    return tuple(table_name for table_name in table_names if table_name in health_tables)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(sys.argv[1:] if argv is None else argv)
    engine = create_engine(settings.database_url.replace("+asyncpg", ""), pool_pre_ping=True)
    with Session(engine) as session:
        session.execute(text(f"SET statement_timeout = {max(0, int(args.statement_timeout_ms))}"))
        session.execute(text(f"SET lock_timeout = {max(0, int(args.lock_timeout_ms))}"))
        payload = ontology_storage_maintenance_report(
            session,
            apply=args.apply,
            table_names=tuple(args.table),
            reindex=args.reindex,
            rewrite=args.rewrite,
            rewrite_health_findings=args.rewrite_health_findings,
            prune_stale_resolution_candidates=args.prune_stale_resolution_candidates,
        )
    print(json.dumps(payload, indent=None if args.json else 2))
    return 0


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument(
        "--reindex",
        action="store_true",
        help=(
            "When applying maintenance, rebuild indexes for selected ontology "
            "scale tables using REINDEX TABLE CONCURRENTLY."
        ),
    )
    parser.add_argument(
        "--rewrite",
        action="store_true",
        help=(
            "When applying maintenance, physically rewrite selected ontology scale "
            "tables with VACUUM FULL. This takes an exclusive table lock."
        ),
    )
    parser.add_argument(
        "--rewrite-health-findings",
        action="store_true",
        help=(
            "When applying maintenance, physically rewrite only selected tables "
            "that the storage health check flags for excessive bytes per row."
        ),
    )
    parser.add_argument(
        "--prune-stale-resolution-candidates",
        action="store_true",
        help=(
            "When applying maintenance, delete stale non-review resolution "
            "candidate rows from inactive contracts or aggregate-first policies "
            "that no longer retain those actions."
        ),
    )
    parser.add_argument(
        "--table",
        action="append",
        choices=STORAGE_FOOTPRINT_TABLES,
        default=[],
        help="Ontology storage table to maintain. Defaults to every scale table.",
    )
    parser.add_argument("--statement-timeout-ms", type=int, default=300_000)
    parser.add_argument(
        "--lock-timeout-ms",
        type=int,
        default=30_000,
        help="Maximum time to wait for table locks during maintenance.",
    )
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    if args.rewrite and args.rewrite_health_findings:
        parser.error("--rewrite and --rewrite-health-findings are mutually exclusive")
    if args.rewrite and not args.table:
        parser.error("--rewrite requires at least one explicit --table")
    if not args.table:
        args.table = list(STORAGE_FOOTPRINT_TABLES)
    return args


if __name__ == "__main__":
    raise SystemExit(main())
