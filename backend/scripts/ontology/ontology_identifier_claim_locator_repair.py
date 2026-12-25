"""Audit and optionally repair missing identifier claim source locators."""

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
from backend.models.assets.edges import AssetEdge  # noqa: F401
from backend.models.knowledge.entities import Entity  # noqa: F401
from backend.models.knowledge.identity_resolution import EntityIdentifierClaim  # noqa: F401
from backend.models.projects.projects import Project
from backend.modules.ontology.identifier_claims.locator_repair import (
    missing_identifier_claim_locator_health,
    repair_missing_identifier_claim_locators_for_project,
)


def identifier_claim_locator_repair_report(
    session: Session,
    *,
    project_id: uuid.UUID | None,
    actor_id: uuid.UUID | None,
    apply: bool,
    max_details: int,
) -> dict[str, Any]:
    project = _resolve_project(session, project_id)
    if project is None:
        return {
            "project": None,
            "error": "no project with missing identifier claim source locators found",
        }

    before = missing_identifier_claim_locator_health(
        session,
        project=project,
        limit=max_details,
    )
    repaired_claims = repair_missing_identifier_claim_locators_for_project(
        session,
        project=project,
        actor_id=actor_id,
    )
    after = missing_identifier_claim_locator_health(
        session,
        project=project,
        limit=max_details,
    )
    if apply:
        session.commit()
    else:
        session.rollback()
    return {
        "project": {
            "id": str(project.id),
            "tenant_id": str(project.tenant_id) if project.tenant_id else None,
            "name": project.name,
        },
        "options": {"apply": apply, "max_details": max_details},
        "before": before,
        "repair": {"repaired_identifier_claims": repaired_claims},
        "after": after,
    }


def _resolve_project(session: Session, project_id: uuid.UUID | None) -> Project | None:
    if project_id is not None:
        return session.get(Project, project_id)
    row = session.execute(
        text(
            """
            SELECT claim.project_id
            FROM entity_identifier_claims claim
            JOIN entities entity
              ON entity.id = claim.entity_id
             AND entity.project_id = claim.project_id
             AND ((entity.tenant_id IS NULL AND claim.tenant_id IS NULL)
                  OR entity.tenant_id = claim.tenant_id)
             AND entity.archived_at IS NULL
            WHERE claim.revoked_at IS NULL
              AND (
                claim.source_locator IS NULL
                OR claim.source_locator = '{}'::jsonb
                OR claim.source_locator = 'null'::jsonb
              )
            GROUP BY claim.project_id
            ORDER BY count(*) DESC, claim.project_id ASC
            LIMIT 1
            """
        )
    ).one_or_none()
    return session.get(Project, row[0]) if row is not None else None


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(sys.argv[1:] if argv is None else argv)
    engine = create_engine(settings.database_url.replace("+asyncpg", ""), pool_pre_ping=True)
    with Session(engine) as session:
        session.execute(
            text(f"SET statement_timeout = {max(0, int(args.statement_timeout_ms))}")
        )
        payload = identifier_claim_locator_repair_report(
            session,
            project_id=args.project_id,
            actor_id=args.actor_id,
            apply=args.apply,
            max_details=max(0, args.max_details),
        )
    print(json.dumps(payload, default=_json_default, indent=None if args.json else 2))
    if payload.get("error"):
        return 2
    if args.strict:
        after = payload.get("after") or {}
        summary = after.get("summary") or {}
        if int(summary.get("missing_source_locator_claims") or 0):
            return 2
    return 0


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-id", type=uuid.UUID, default=None)
    parser.add_argument("--actor-id", type=uuid.UUID, default=None)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--max-details", type=int, default=25)
    parser.add_argument("--statement-timeout-ms", type=int, default=300_000)
    parser.add_argument("--strict", action="store_true")
    parser.add_argument("--json", action="store_true")
    return parser.parse_args(argv)


def _json_default(value: Any) -> str | None:
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, datetime | date):
        return value.isoformat()
    return None


if __name__ == "__main__":
    raise SystemExit(main())
