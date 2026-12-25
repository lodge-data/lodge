"""CLI wrapper for the rollback-only identity-resolution scale harness."""

from __future__ import annotations

import argparse
import json
import sys
import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import text
from sqlmodel import Session, create_engine

from backend.config import settings
from backend.models.projects.projects import Project
from backend.modules.ontology.tabular_mapping.sources.composite_key_repair import (
    apply_source_defined_composite_key_disambiguators,
)
from backend.scripts.ontology.ontology_resolution_scale_harness import collect_resolution_scale_harness


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(sys.argv[1:] if argv is None else argv)
    engine = create_engine(settings.database_url.replace("+asyncpg", ""), pool_pre_ping=True)
    with Session(engine) as session:
        session.execute(
            text(f"SET statement_timeout = {max(0, int(args.statement_timeout_ms))}"),
        )
        source_repairs = _apply_source_composite_key_repairs(session, args)
        payload = collect_resolution_scale_harness(
            session,
            project_id=args.project_id,
            entity_types=args.entity_type,
            audit_only=args.audit_only,
            apply_auto_merge=not args.no_auto_merge,
            sample_size=max(0, args.sample_size),
            max_entity_types=args.max_entity_types,
            sync_source_defined_contracts=not args.skip_source_defined_contract_sync,
            auto_repair_source_composite_keys=args.auto_repair_source_composite_keys,
        )
        if source_repairs:
            payload["source_composite_key_repairs"] = source_repairs
    if args.json:
        print(json.dumps(payload, default=_json_default, separators=(",", ":"), sort_keys=True))
    else:
        print(json.dumps(payload, indent=2, default=_json_default, sort_keys=True))
    return 0 if payload.get("gate_status") == "pass" else 2


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run rollback-only identity-resolution profiling for live-sized projects."
    )
    parser.add_argument("--project-id", type=uuid.UUID, default=None)
    parser.add_argument("--entity-type", action="append", default=None)
    parser.add_argument("--max-entity-types", type=int, default=None)
    parser.add_argument("--sample-size", type=int, default=10)
    parser.add_argument("--audit-only", action="store_true")
    parser.add_argument("--no-auto-merge", action="store_true")
    parser.add_argument("--skip-source-defined-contract-sync", action="store_true")
    parser.add_argument("--auto-repair-source-composite-keys", action="store_true")
    parser.add_argument(
        "--source-composite-key-disambiguator",
        action="append",
        default=[],
        metavar="MAPPING_ID:PROPERTY_PATH[,PROPERTY_PATH...]",
        help=(
            "Temporarily append declared source property paths to a mapping's "
            "source-defined composite key before running the rollback-only harness."
        ),
    )
    parser.add_argument("--statement-timeout-ms", type=int, default=300_000)
    parser.add_argument("--json", action="store_true")
    return parser.parse_args(argv)


def _apply_source_composite_key_repairs(
    session: Session,
    args: argparse.Namespace,
) -> list[dict[str, Any]]:
    raw_repairs = list(args.source_composite_key_disambiguator or [])
    if not raw_repairs:
        return []
    if args.project_id is None:
        raise SystemExit("--project-id is required with --source-composite-key-disambiguator")
    if args.skip_source_defined_contract_sync:
        raise SystemExit(
            "--source-composite-key-disambiguator requires source-defined contract sync"
        )
    project = session.get(Project, args.project_id)
    if project is None:
        raise SystemExit(f"project not found: {args.project_id}")
    repairs: list[dict[str, Any]] = []
    for raw in raw_repairs:
        mapping_id, property_paths = _parse_source_composite_key_repair(raw)
        repairs.append(
            apply_source_defined_composite_key_disambiguators(
                session,
                mapping_id=mapping_id,
                tenant_id=project.tenant_id,
                project_id=project.id,
                property_paths=property_paths,
                dry_run=False,
                sync_contract=False,
            )
        )
    session.flush()
    return repairs


def _parse_source_composite_key_repair(raw: str) -> tuple[uuid.UUID, list[str]]:
    mapping_text, separator, paths_text = raw.partition(":")
    if not separator:
        raise SystemExit("--source-composite-key-disambiguator must be MAPPING_ID:PROPERTY_PATH")
    try:
        mapping_id = uuid.UUID(mapping_text.strip())
    except ValueError as exc:
        raise SystemExit(f"invalid mapping id in source composite-key repair: {raw!r}") from exc
    paths = [item.strip() for item in paths_text.split(",") if item.strip()]
    if not paths:
        raise SystemExit(f"no property paths supplied for mapping {mapping_id}")
    return mapping_id, paths


def _json_default(value: Any) -> str | None:
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, datetime | date):
        return value.isoformat()
    return None


if __name__ == "__main__":
    raise SystemExit(main())
