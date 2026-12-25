"""Audit and optionally revoke duplicate and shadowed source-defined identifier claims."""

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
from backend.models.knowledge.identity_resolution import EntityIdentifierClaim  # noqa: F401
from backend.models.projects.projects import Project
from backend.modules.ontology.identifier_claims.source_defined_health import (
    duplicate_source_defined_claim_health,
    project_with_duplicate_source_defined_claims,
)
from backend.modules.ontology.tabular_mapping.identifiers.cleanup import (
    revoke_superseded_source_defined_identifier_claims_for_project,
    revoke_unlocated_shadow_identifier_claims_for_project,
)


def source_defined_claim_cleanup_report(
    session: Session,
    *,
    project_id: uuid.UUID | None,
    entity_type_name: str | None,
    apply: bool,
    max_details: int,
) -> dict[str, Any]:
    project = _resolve_project(session, project_id)
    if project is None:
        return {
            "project": None,
            "error": "no project with duplicate source-defined identifier claims found",
        }

    before = duplicate_source_defined_claim_health(
        session,
        project=project,
        entity_type_name=entity_type_name,
        limit=max_details,
    )
    revoked = revoke_superseded_source_defined_identifier_claims_for_project(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name=entity_type_name,
    )
    shadows_revoked = revoke_unlocated_shadow_identifier_claims_for_project(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name=entity_type_name,
    )
    after = duplicate_source_defined_claim_health(
        session,
        project=project,
        entity_type_name=entity_type_name,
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
        "options": {
            "apply": apply,
            "entity_type_name": entity_type_name,
            "max_details": max_details,
        },
        "before": before,
        "cleanup": {
            "revoked_identifier_claims": revoked,
            "revoked_unlocated_shadow_claims": shadows_revoked,
        },
        "after": after,
    }


def _resolve_project(session: Session, project_id: uuid.UUID | None) -> Project | None:
    if project_id is not None:
        return session.get(Project, project_id)
    return project_with_duplicate_source_defined_claims(session)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(sys.argv[1:] if argv is None else argv)
    engine = create_engine(settings.database_url.replace("+asyncpg", ""), pool_pre_ping=True)
    with Session(engine) as session:
        session.execute(text(f"SET statement_timeout = {max(0, int(args.statement_timeout_ms))}"))
        payload = source_defined_claim_cleanup_report(
            session,
            project_id=args.project_id,
            entity_type_name=args.entity_type_name,
            apply=args.apply,
            max_details=max(0, args.max_details),
        )
    print(json.dumps(payload, default=_json_default, indent=None if args.json else 2))
    if payload.get("error"):
        return 2
    if args.strict:
        after = payload.get("after") or {}
        summary = after.get("summary") or {}
        if int(summary.get("redundant_active_claims") or 0):
            return 2
    return 0


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-id", type=uuid.UUID, default=None)
    parser.add_argument("--entity-type-name", default=None)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--max-details", type=int, default=25)
    parser.add_argument("--statement-timeout-ms", type=int, default=300_000)
    parser.add_argument("--strict", action="store_true")
    parser.add_argument("--json", action="store_true")
    return parser.parse_args(argv)


def _json_default(value: Any) -> str:
    if isinstance(value, datetime | date | uuid.UUID):
        return str(value)
    return repr(value)


if __name__ == "__main__":
    raise SystemExit(main())
