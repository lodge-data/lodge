"""Audit and prune optional entity profiles for disabled resolution contracts."""

from __future__ import annotations

import argparse
import json
import sys
import uuid
from typing import Any

from sqlalchemy import text
from sqlmodel import Session, create_engine

from backend.config import settings
from backend.models.knowledge.entities import Entity  # noqa: F401
from backend.models.knowledge.entity_profiles import EntityProfile  # noqa: F401
from backend.models.knowledge.identity_resolution import EntityResolutionContract  # noqa: F401
from backend.modules.ontology.entity_profiles.retention import (
    prune_profiles_for_disabled_resolution_contracts,
)


def entity_profile_retention_report(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID | None,
    apply: bool,
    preserve_user_overrides: bool,
) -> dict[str, Any]:
    result = prune_profiles_for_disabled_resolution_contracts(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        dry_run=not apply,
        preserve_user_overrides=preserve_user_overrides,
    )
    if apply:
        session.commit()
    else:
        session.rollback()
    return {
        "options": {
            "apply": apply,
            "tenant_id": str(tenant_id) if tenant_id else None,
            "project_id": str(project_id) if project_id else None,
            "preserve_user_overrides": preserve_user_overrides,
        },
        "result": {
            "candidate_profiles": result.candidate_profiles,
            "profiles_pruned": result.profiles_pruned,
            "profiles_preserved_by_user_override": result.profiles_preserved_by_user_override,
            "dry_run": result.dry_run,
        },
    }


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(sys.argv[1:] if argv is None else argv)
    engine = create_engine(settings.database_url.replace("+asyncpg", ""), pool_pre_ping=True)
    with Session(engine) as session:
        session.execute(text(f"SET statement_timeout = {max(0, int(args.statement_timeout_ms))}"))
        payload = entity_profile_retention_report(
            session,
            tenant_id=args.tenant_id,
            project_id=args.project_id,
            apply=args.apply,
            preserve_user_overrides=not args.prune_user_overrides,
        )
    print(json.dumps(payload, indent=None if args.json else 2))
    unpruned_count = payload["result"]["candidate_profiles"] - payload["result"]["profiles_pruned"]
    if args.strict and unpruned_count > 0:
        return 2
    return 0


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tenant-id", type=uuid.UUID, default=None)
    parser.add_argument("--project-id", type=uuid.UUID, default=None)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--prune-user-overrides", action="store_true")
    parser.add_argument("--statement-timeout-ms", type=int, default=300_000)
    parser.add_argument("--strict", action="store_true")
    parser.add_argument("--json", action="store_true")
    return parser.parse_args(argv)


if __name__ == "__main__":
    raise SystemExit(main())
