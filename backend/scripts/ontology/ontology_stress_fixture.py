"""Generate a source-backed ontology stress fixture for scale verification."""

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
from backend.modules.ontology.stress_fixture import (
    OntologyStressFixtureConfig,
    create_ontology_stress_fixture,
)


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-id", type=uuid.UUID, required=True)
    parser.add_argument("--batch-tag", default=None)
    parser.add_argument("--author-groups", type=int, default=1_000)
    parser.add_argument("--author-duplicates", type=int, default=3)
    parser.add_argument("--publication-groups", type=int, default=1_000)
    parser.add_argument("--publication-duplicates", type=int, default=2)
    parser.add_argument("--institution-groups", type=int, default=100)
    parser.add_argument("--institution-duplicates", type=int, default=2)
    parser.add_argument("--relationships", type=int, default=5_000)
    parser.add_argument("--derived-mentions", type=int, default=1_000)
    parser.add_argument("--same-name-author-groups", type=int, default=50)
    parser.add_argument("--publication-conflict-groups", type=int, default=0)
    parser.add_argument("--semantic-fact-lift-rows", type=int, default=0)
    parser.add_argument("--probabilistic-groups", type=int, default=0)
    parser.add_argument("--probabilistic-duplicates", type=int, default=2)
    parser.add_argument("--probabilistic-review-groups", type=int, default=0)
    parser.add_argument("--statement-timeout-ms", type=int, default=3_600_000)
    parser.add_argument("--json", action="store_true")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(sys.argv[1:] if argv is None else argv)
    batch_tag = args.batch_tag or f"stress-{datetime.utcnow().strftime('%Y%m%d%H%M%S')}"
    engine = create_engine(settings.database_url.replace("+asyncpg", ""), pool_pre_ping=True)
    with Session(engine) as session:
        session.execute(text(f"SET statement_timeout = {max(0, int(args.statement_timeout_ms))}"))
        payload = create_ontology_stress_fixture(
            session,
            config=OntologyStressFixtureConfig(
                project_id=args.project_id,
                batch_tag=batch_tag,
                author_groups=args.author_groups,
                author_duplicates=args.author_duplicates,
                publication_groups=args.publication_groups,
                publication_duplicates=args.publication_duplicates,
                institution_groups=args.institution_groups,
                institution_duplicates=args.institution_duplicates,
                relationships=args.relationships,
                derived_mentions=args.derived_mentions,
                same_name_author_groups=args.same_name_author_groups,
                publication_conflict_groups=args.publication_conflict_groups,
                semantic_fact_lift_rows=args.semantic_fact_lift_rows,
                probabilistic_groups=args.probabilistic_groups,
                probabilistic_duplicates=args.probabilistic_duplicates,
                probabilistic_review_groups=args.probabilistic_review_groups,
            ),
        )
        session.commit()
    print(json.dumps(payload, default=_json_default, indent=None if args.json else 2))
    return 0


def _json_default(value: Any) -> str | None:
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, datetime | date):
        return value.isoformat()
    return None


if __name__ == "__main__":
    raise SystemExit(main())
