"""Seed a governed sports relationship vocabulary and remap existing edges.

Extraction emits open-vocabulary predicates; at corpus scale that yields
thousands of surface variants (plays_for / played_for / rostered_on ...)
and a long narrative tail (confirmed, was_ranked_behind) that reads as
graph noise. This script:

1. Seeds ``RelationshipTypeDefinition`` rows (idempotent by name) whose
   ``predicate_aliases`` fold the measured surface variants into one
   governed type each.
2. ``--remap``: renames existing ``entity_relationships`` rows whose
   type matches a governed alias to the governed name.
3. ``--route-ungoverned``: flips edges whose type is still ungoverned to
   ``review_status='proposed'`` so accepted-only read surfaces (the
   graph projection) stop rendering them while the rows survive as
   provenance and training data. Governed edges are flipped back to
   accepted if a previous run proposed them.

Usage:
    python -m backend.scripts.ontology.ontology_seed_sports_relationship_vocabulary \
        --project-id <uuid> [--remap] [--route-ungoverned]
"""

from __future__ import annotations

import argparse
import json
import sys
import uuid
from typing import cast

from sqlalchemy import text
from sqlalchemy.engine import CursorResult
from sqlmodel import Session

from backend.models.projects.projects import Project
from backend.modules.ontology.relationship_core import normalize_predicate
from backend.scripts.ontology.ontology_cli_db import create_ontology_cli_engine

# (name, display, from_type, to_type, cardinality, aliases)
SPORTS_RELATIONSHIP_VOCABULARY: list[tuple[str, str, str, str, str, list[str]]] = [
    (
        "plays_for",
        "Plays for",
        "person",
        "sports_team",
        "many_to_one",
        [
            "played_for",
            "rostered_on",
            "member_of_roster",
            "listed_on_roster_of",
            "listed_on_roster",
            "listed_on_roster_for",
            "rostered_in",
            "roster_member_of",
            "on_roster_of",
            "player_on_team",
            "rostered_by",
            "member_of_team",
            "plays_on",
            "on_team",
        ],
    ),
    (
        "has_player",
        "Has player",
        "sports_team",
        "person",
        "one_to_many",
        [
            "has_roster_member",
            "has_roster_entry",
            "has_roster_player",
        ],
    ),
    (
        "member_of",
        "Member of",
        "*",
        "*",
        "many_to_one",
        [
            "member_of_conference",
            "belongs_to",
        ],
    ),
    (
        "played_against",
        "Played against",
        "sports_team",
        "sports_team",
        "many_to_many",
        [
            "plays_against",
            "scheduled_against",
            "scheduled_to_play",
            "faced",
            "played",
            "matched_up_against",
        ],
    ),
    (
        "defeated",
        "Defeated",
        "sports_team",
        "sports_team",
        "many_to_many",
        [
            "beat",
            "won_against",
        ],
    ),
    (
        "lost_to",
        "Lost to",
        "sports_team",
        "sports_team",
        "many_to_many",
        [
            "fell_to",
        ],
    ),
    (
        "committed_to",
        "Committed to",
        "person",
        "sports_team",
        "many_to_one",
        [
            "commits_to",
            "verbally_committed_to",
            "verbal_commitment_to",
        ],
    ),
    (
        "signed_with",
        "Signed with",
        "person",
        "sports_team",
        "many_to_one",
        [
            "signed_letter_of_intent_with",
        ],
    ),
    (
        "transferred_to",
        "Transferred to",
        "person",
        "sports_team",
        "many_to_one",
        [
            "transfers_to",
        ],
    ),
    ("transferred_from", "Transferred from", "person", "sports_team", "many_to_one", []),
    (
        "coaches",
        "Coaches",
        "person",
        "sports_team",
        "many_to_one",
        [
            "coached",
            "coached_at",
            "head_coach_of",
            "became_head_coach_of",
            "coach_of",
            "coach_at",
            "coaches_for",
            "coaches_at",
        ],
    ),
    (
        "attends",
        "Attends",
        "person",
        "organization",
        "many_to_one",
        [
            "attended",
            "enrolled_at",
            "enrolls_at",
        ],
    ),
    (
        "drafted_by",
        "Drafted by",
        "person",
        "sports_team",
        "many_to_one",
        [
            "selected_by",
        ],
    ),
    (
        "works_for",
        "Works for",
        "person",
        "organization",
        "many_to_one",
        [
            "employed_by",
            "worked_for",
            "works_at",
            "worked_at",
        ],
    ),
    (
        "visited",
        "Visited",
        "person",
        "organization",
        "many_to_many",
        [
            "official_visit_to",
            "officially_visited",
            "took_official_visit_to",
        ],
    ),
    (
        "offered",
        "Offered",
        "sports_team",
        "person",
        "many_to_many",
        [
            "offered_scholarship_to",
            "extended_offer_to",
            "made_offer_to",
        ],
    ),
    (
        "recruited_by",
        "Recruited by",
        "person",
        "sports_team",
        "many_to_many",
        [
            "being_recruited_by",
        ],
    ),
    (
        "teammate_of",
        "Teammate of",
        "person",
        "person",
        "many_to_many",
        [
            "teammates_with",
        ],
    ),
    ("represents", "Represents", "person", "*", "many_to_one", []),
    (
        "associated_with",
        "Associated with",
        "*",
        "*",
        "many_to_many",
        [
            "affiliated_with",
            "linked_to",
            "connected_to",
        ],
    ),
    ("authored", "Authored", "person", "*", "one_to_many", ["wrote"]),
    ("born_in", "Born in", "person", "place", "many_to_one", []),
]


def _normalized_aliases(name: str, aliases: list[str]) -> list[str]:
    """One normalization path for both seeding and remapping."""

    return sorted({normalize_predicate(alias) for alias in aliases} - {name})


def _tenant_clause(column: str = "tenant_id") -> str:
    return f"((CAST(:tenant_id AS uuid) IS NULL AND {column} IS NULL) OR {column} = :tenant_id)"


def _properties_cast_target(session: Session) -> str:
    properties_type = session.execute(
        text(
            "SELECT data_type FROM information_schema.columns "
            "WHERE table_name = 'entity_relationships' AND column_name = 'properties'"
        )
    ).scalar()
    if properties_type not in ("json", "jsonb"):
        raise RuntimeError(
            f"unexpected properties column type {properties_type!r}; expected json or jsonb"
        )
    return str(properties_type)


def seed_vocabulary(session: Session, project: Project) -> dict[str, int]:
    counts = {"created": 0, "updated_aliases": 0, "unchanged": 0}
    for name, display, from_type, to_type, cardinality, aliases in SPORTS_RELATIONSHIP_VOCABULARY:
        normalized_aliases = _normalized_aliases(name, aliases)
        existing = session.execute(
            text(
                "SELECT id, predicate_aliases FROM relationship_type_definitions "
                "WHERE project_id = :project_id AND name = :name"
            ),
            {"project_id": project.id, "name": name},
        ).first()
        if existing is None:
            session.execute(
                text(
                    """
                    INSERT INTO relationship_type_definitions
                        (id, tenant_id, project_id, name, display_name,
                         from_entity_type, to_entity_type, cardinality,
                         properties, predicate_aliases,
                         qualifier_discriminators, inference_enabled,
                         inference_policy, created_at, updated_at)
                    VALUES
                        (gen_random_uuid(), :tenant_id, :project_id, :name,
                         :display_name, :from_type, :to_type, :cardinality,
                         '[]', CAST(:aliases AS jsonb), '[]', false, '{}',
                         now(), now())
                    """
                ),
                {
                    "tenant_id": project.tenant_id,
                    "project_id": project.id,
                    "name": name,
                    "display_name": display,
                    "from_type": from_type,
                    "to_type": to_type,
                    "cardinality": cardinality,
                    "aliases": json.dumps(normalized_aliases),
                },
            )
            counts["created"] += 1
            continue
        merged = sorted(set(existing.predicate_aliases or []) | set(normalized_aliases))
        if merged != sorted(existing.predicate_aliases or []):
            session.execute(
                text(
                    "UPDATE relationship_type_definitions "
                    "SET predicate_aliases = CAST(:aliases AS jsonb), updated_at = now() "
                    "WHERE id = :id"
                ),
                {"id": existing.id, "aliases": json.dumps(merged)},
            )
            counts["updated_aliases"] += 1
        else:
            counts["unchanged"] += 1
    return counts


def remap_edges(session: Session, project: Project) -> dict[str, int]:
    # Older databases carry json (not jsonb) properties columns; build the
    # concatenation against jsonb and cast back to whatever the column is.
    cast_target = _properties_cast_target(session)
    remapped = 0
    for name, _, _, _, _, aliases in SPORTS_RELATIONSHIP_VOCABULARY:
        normalized_aliases = _normalized_aliases(name, aliases)
        if not normalized_aliases:
            continue
        result = session.execute(
            text(
                "UPDATE entity_relationships "
                "SET relationship_type = :name, "
                "properties = CAST(COALESCE(CAST(properties AS jsonb), '{}') "
                "|| jsonb_build_object("
                "'predicate_governed_from', relationship_type) "
                f"AS {cast_target}), "
                "updated_at = now() "
                "WHERE project_id = :project_id "
                f"AND {_tenant_clause()} "
                "AND relationship_type = ANY(:aliases)"
            ),
            {
                "name": name,
                "project_id": project.id,
                "tenant_id": project.tenant_id,
                "aliases": normalized_aliases,
            },
        )
        remapped += cast(CursorResult, result).rowcount or 0
    return {"edges_remapped": remapped}


def route_ungoverned(session: Session, project: Project) -> dict[str, int]:
    governed = [name for name, *_ in SPORTS_RELATIONSHIP_VOCABULARY]
    cast_target = _properties_cast_target(session)
    proposed = session.execute(
        text(
            "UPDATE entity_relationships SET review_status = 'proposed', "
            "properties = CAST(COALESCE(CAST(properties AS jsonb), '{}') "
            "|| jsonb_build_object('__vocab_routed__', true) "
            f"AS {cast_target}), "
            "updated_at = now() "
            "WHERE project_id = :project_id "
            f"AND {_tenant_clause()} "
            "AND review_status = 'accepted' "
            "AND NOT (relationship_type = ANY(:governed))"
        ),
        {"project_id": project.id, "tenant_id": project.tenant_id, "governed": governed},
    )
    # Restore only edges THIS routing demoted; an edge a human reviewer
    # proposed through the normal pipeline stays proposed.
    restored = session.execute(
        text(
            "UPDATE entity_relationships SET review_status = 'accepted', "
            "properties = CAST(CAST(properties AS jsonb) - '__vocab_routed__' "
            f"AS {cast_target}), "
            "updated_at = now() "
            "WHERE project_id = :project_id "
            f"AND {_tenant_clause()} "
            "AND review_status = 'proposed' "
            "AND CAST(properties AS jsonb) ? '__vocab_routed__' "
            "AND relationship_type = ANY(:governed)"
        ),
        {"project_id": project.id, "tenant_id": project.tenant_id, "governed": governed},
    )
    return {
        "edges_routed_to_review": cast(CursorResult, proposed).rowcount or 0,
        "edges_restored_accepted": cast(CursorResult, restored).rowcount or 0,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-id", required=True)
    parser.add_argument("--remap", action="store_true")
    parser.add_argument("--route-ungoverned", action="store_true")
    args = parser.parse_args(sys.argv[1:] if argv is None else argv)

    with Session(create_ontology_cli_engine()) as session:
        project = session.get(Project, uuid.UUID(args.project_id))
        if project is None:
            print(f"project {args.project_id} not found", file=sys.stderr)
            return 1
        summary: dict[str, int] = seed_vocabulary(session, project)
        if args.remap:
            summary.update(remap_edges(session, project))
        if args.route_ungoverned:
            summary.update(route_ungoverned(session, project))
        session.commit()
    print(json.dumps(summary))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
