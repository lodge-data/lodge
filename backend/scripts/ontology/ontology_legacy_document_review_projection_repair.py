"""Repair legacy document projection runs blocked on entity-resolution review."""

from __future__ import annotations

import argparse
import json
import uuid

from sqlmodel import Session, create_engine

from backend.config import settings
from backend.models.projects.projects import Project
from backend.modules.ontology.document_projectors.legacy_review_repair import (
    legacy_document_review_projection_repair_plan,
    repair_legacy_document_review_projection_blocks,
)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--project-id", required=True)
    parser.add_argument("--limit", type=int, default=20)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()

    engine = create_engine(settings.database_url.replace("+asyncpg", ""))
    with Session(engine) as session:
        project = session.get(Project, uuid.UUID(args.project_id))
        if project is None:
            raise SystemExit(f"project not found: {args.project_id}")
        if args.apply:
            payload = repair_legacy_document_review_projection_blocks(
                session,
                project=project,
                limit=args.limit,
            )
            session.commit()
        else:
            payload = legacy_document_review_projection_repair_plan(
                session,
                project=project,
                limit=args.limit,
            )
        print(json.dumps(payload, default=str, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
