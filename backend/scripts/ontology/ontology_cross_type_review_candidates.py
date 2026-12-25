"""Propose cross-type same-name duplicates for adjudication.

Resolution blocks within an entity type, so the same real-world thing
split across variant types by extraction (Florida State as sports_team /
organization / university) never pairs. This lane finds same-normalized-
name groups spanning multiple compatible types, pairs one representative
per type (highest mention count), and records review decisions plus
review candidates so the standard adjudication machinery judges them.
Nothing auto-merges: cross-type pairs are exactly where same-name traps
live, so every pair goes through a verdict.

Idempotent per pair (existing open decisions for a pair are reused).

Usage:
    python -m backend.scripts.ontology.ontology_cross_type_review_candidates \
        --project-id <uuid> [--types sports_team,organization,...] [--limit 500]
"""

from __future__ import annotations

import argparse
import json
import sys
import uuid
from collections import defaultdict

from sqlalchemy import text
from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.identity_resolution import (
    RESOLUTION_CANDIDATE_REVIEW,
    EntityResolutionCandidate,
    EntityResolutionRun,
)
from backend.models.pipelines import runs as _runs  # noqa: F401  FK registry
from backend.models.projects.projects import Project
from backend.modules.ontology.resolution.decisions import (
    record_resolution_decision_pair,
)
from backend.scripts.ontology.ontology_cli_db import create_ontology_cli_engine

DEFAULT_COMPATIBLE_TYPES = (
    "sports_team",
    "organization",
    "university",
    "school",
    "conference",
)
CROSS_TYPE_SOURCE_KIND = "cross_type_name"


def propose_cross_type_pairs(
    session: Session,
    *,
    project: Project,
    compatible_types: tuple[str, ...],
    limit: int = 0,
) -> dict[str, int]:
    rows = session.execute(
        text(
            "SELECT DISTINCT ON (name_key, entity_type) id, entity_type, name_key FROM ("
            "  SELECT id, entity_type, mention_count, "
            "    lower(regexp_replace(canonical_name, '[^a-zA-Z0-9 ]', '', 'g')) AS name_key"
            "  FROM entities"
            "  WHERE project_id = :project_id AND archived_at IS NULL"
            "    AND entity_type = ANY(:types)"
            "    AND length(canonical_name) > 2"
            ") ranked ORDER BY name_key, entity_type, mention_count DESC"
        ),
        {"project_id": project.id, "types": list(compatible_types)},
    ).all()
    groups: dict[str, list[uuid.UUID]] = defaultdict(list)
    for entity_id, _, name_key in rows:
        if name_key.strip():
            groups[name_key].append(entity_id)

    contract_row = session.execute(
        text(
            "SELECT id, version, entity_type_name FROM entity_resolution_contracts "
            "WHERE project_id = :project_id AND enabled "
            "AND entity_type_name = ANY(:types) ORDER BY entity_type_name LIMIT 1"
        ),
        {"project_id": project.id, "types": list(compatible_types)},
    ).first()
    if contract_row is None:
        raise RuntimeError("no enabled resolution contract among compatible types")
    run: EntityResolutionRun | None = None

    def _ensure_run() -> EntityResolutionRun:
        # Lazy: an idempotent re-run that proposes nothing must not
        # accumulate orphan run rows.
        nonlocal run
        if run is None:
            run = EntityResolutionRun(
                tenant_id=project.tenant_id,
                project_id=project.id,
                contract_id=contract_row.id,
                contract_version=int(contract_row.version or 1),
                entity_type_name=contract_row.entity_type_name,
                status="completed",
            )
            session.add(run)
            session.flush()
        return run

    counts = {"groups": 0, "pairs_proposed": 0, "pairs_existing": 0}
    for name_key, member_ids in sorted(groups.items()):
        if len(member_ids) < 2:
            continue
        counts["groups"] += 1
        members: list[Entity] = []
        for entity_id in member_ids:
            member = session.get(Entity, entity_id)
            if member is not None:
                members.append(member)
        if len(members) < 2:
            continue
        members.sort(key=lambda m: (-(m.mention_count or 0), str(m.id)))
        source = members[0]
        for candidate in members[1:]:
            decision = record_resolution_decision_pair(
                session,
                project_id=project.id,
                tenant_id=project.tenant_id,
                source_entity=source,
                candidate_entity=candidate,
                source_kind=CROSS_TYPE_SOURCE_KIND,
                evidence_label="cross_type_name_match",
                evidence_value=name_key[:2048],
                allow_cross_type=True,
            )
            existing_candidate = session.execute(
                text(
                    "SELECT 1 FROM entity_resolution_candidates "
                    "WHERE decision_id = :decision_id LIMIT 1"
                ),
                {"decision_id": decision.id},
            ).first()
            if existing_candidate is not None:
                counts["pairs_existing"] += 1
                continue
            session.add(
                EntityResolutionCandidate(
                    tenant_id=project.tenant_id,
                    project_id=project.id,
                    run_id=_ensure_run().id,
                    contract_id=contract_row.id,
                    contract_version=int(contract_row.version or 1),
                    entity_type_name=source.entity_type,
                    pair_key=decision.pair_key,
                    source_entity_id=source.id,
                    candidate_entity_id=candidate.id,
                    source_kind=CROSS_TYPE_SOURCE_KIND,
                    score=0.5,
                    action=RESOLUTION_CANDIDATE_REVIEW,
                    explanation=(
                        "Same normalized name across entity types; needs an "
                        "evidence verdict, never an automatic merge."
                    ),
                    evidence={"name_key": name_key, "cross_type": True},
                    decision_id=decision.id,
                )
            )
            counts["pairs_proposed"] += 1
            if limit and counts["pairs_proposed"] >= limit:
                session.flush()
                return counts
    session.flush()
    return counts


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-id", required=True)
    parser.add_argument("--types", default=",".join(DEFAULT_COMPATIBLE_TYPES))
    parser.add_argument("--limit", type=int, default=0)
    args = parser.parse_args(sys.argv[1:] if argv is None else argv)

    with Session(create_ontology_cli_engine()) as session:
        project = session.get(Project, uuid.UUID(args.project_id))
        if project is None:
            print(f"project {args.project_id} not found", file=sys.stderr)
            return 1
        counts = propose_cross_type_pairs(
            session,
            project=project,
            compatible_types=tuple(t.strip() for t in args.types.split(",") if t.strip()),
            limit=args.limit,
        )
        session.commit()
    print(json.dumps(counts))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
