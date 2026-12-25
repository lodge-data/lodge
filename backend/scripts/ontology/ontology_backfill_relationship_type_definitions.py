"""Backfill governed relationship type definitions from observed edges.

This is a repair command for projects whose historical extraction path wrote
open-vocabulary predicates directly to ``entity_relationships``. It does not
rename or delete relationship rows. It registers every observed predicate as a
project-scoped relationship type and relaxes endpoint constraints on existing
definitions whose observed edges already violate their declared endpoints.

The result is intentionally conservative for data preservation: observed
predicates become wildcard ``* -> *`` definitions with inference disabled.
Operators can later merge/remap predicate aliases through the normal ontology
governance lane without losing provenance.

Usage:
    python -m backend.scripts.ontology.ontology_backfill_relationship_type_definitions \
        --project-id <uuid> --apply
"""

from __future__ import annotations

import argparse
import json
import sys
import uuid
from typing import Any, cast

from sqlalchemy import text
from sqlalchemy.engine import CursorResult
from sqlmodel import Session

from backend.models.projects.projects import Project
from backend.scripts.ontology.ontology_cli_db import create_ontology_cli_engine

REPAIR_SCHEMA = "lodge.relationship_type_definition_backfill.v1"


def relationship_type_definition_gap_summary(
    session: Session,
    project: Project,
) -> dict[str, int]:
    row = session.execute(
        text(
            f"""
            WITH scoped_relationships AS MATERIALIZED (
                SELECT
                    r.relationship_type,
                    r.from_entity_id,
                    r.to_entity_id,
                    r.project_id,
                    r.tenant_id
                FROM entity_relationships r
                WHERE r.project_id = :project_id
                  AND {_tenant_predicate("r")}
            )
            SELECT
                count(*)::bigint AS relationship_edges,
                count(DISTINCT r.relationship_type)::bigint AS relationship_types,
                count(*) FILTER (WHERE d.id IS NULL)::bigint
                    AS undefined_relationship_type_edges,
                count(DISTINCT r.relationship_type) FILTER (WHERE d.id IS NULL)::bigint
                    AS undefined_relationship_types,
                count(*) FILTER (
                    WHERE d.id IS NOT NULL
                      AND f.id IS NOT NULL
                      AND t.id IS NOT NULL
                      AND (
                        (d.from_entity_type != '*' AND d.from_entity_type != f.entity_type)
                        OR (d.to_entity_type != '*' AND d.to_entity_type != t.entity_type)
                      )
                )::bigint AS endpoint_type_mismatch_edges,
                count(DISTINCT d.name) FILTER (
                    WHERE d.id IS NOT NULL
                      AND f.id IS NOT NULL
                      AND t.id IS NOT NULL
                      AND (
                        (d.from_entity_type != '*' AND d.from_entity_type != f.entity_type)
                        OR (d.to_entity_type != '*' AND d.to_entity_type != t.entity_type)
                      )
                )::bigint AS endpoint_type_mismatch_relationship_types
            FROM scoped_relationships r
            LEFT JOIN entities f
              ON f.id = r.from_entity_id
             AND f.project_id = r.project_id
             AND f.tenant_id IS NOT DISTINCT FROM r.tenant_id
            LEFT JOIN entities t
              ON t.id = r.to_entity_id
             AND t.project_id = r.project_id
             AND t.tenant_id IS NOT DISTINCT FROM r.tenant_id
            LEFT JOIN relationship_type_definitions d
              ON d.project_id = r.project_id
             AND d.tenant_id IS NOT DISTINCT FROM r.tenant_id
             AND d.name = r.relationship_type
             AND d.deprecated_at IS NULL
            """
        ),
        _project_params(project),
    ).mappings().one()
    return {key: int(row[key] or 0) for key in row.keys()}


def backfill_observed_relationship_type_definitions(
    session: Session,
    project: Project,
    *,
    apply: bool,
) -> dict[str, Any]:
    before = relationship_type_definition_gap_summary(session, project)
    result: dict[str, Any] = {
        "schema": REPAIR_SCHEMA,
        "project_id": str(project.id),
        "tenant_id": str(project.tenant_id) if project.tenant_id else None,
        "applied": apply,
        "before": before,
        "inserted_missing_definitions": 0,
        "relaxed_existing_definitions": 0,
        "after": before,
    }
    if not apply:
        return result

    inserted = session.execute(
        text(
            f"""
            INSERT INTO relationship_type_definitions (
                id,
                tenant_id,
                project_id,
                name,
                display_name,
                description,
                from_entity_type,
                to_entity_type,
                cardinality,
                properties,
                predicate_aliases,
                qualifier_discriminators,
                inference_enabled,
                inference_policy,
                created_at,
                updated_at
            )
            SELECT
                gen_random_uuid(),
                :tenant_id,
                :project_id,
                observed.relationship_type,
                left(initcap(replace(observed.relationship_type, '_', ' ')), 128),
                :description,
                '*',
                '*',
                CASE
                    WHEN observed.relationship_type = 'specialization_of'
                    THEN 'many_to_one'
                    ELSE 'many_to_many'
                END,
                '[]'::jsonb,
                '[]'::jsonb,
                '[]'::jsonb,
                false,
                jsonb_build_object(
                    'schema', :repair_schema,
                    'source', 'observed_project_relationships',
                    'auto_accept', false,
                    'observed_relationship_edges', observed.edge_count
                ),
                now(),
                now()
            FROM (
                SELECT r.relationship_type, count(*)::bigint AS edge_count
                FROM entity_relationships r
                LEFT JOIN relationship_type_definitions d
                  ON d.project_id = r.project_id
                 AND d.tenant_id IS NOT DISTINCT FROM r.tenant_id
                 AND d.name = r.relationship_type
                 AND d.deprecated_at IS NULL
                WHERE r.project_id = :project_id
                  AND {_tenant_predicate("r")}
                  AND d.id IS NULL
                GROUP BY r.relationship_type
            ) observed
            """
        ),
        {
            **_project_params(project),
            "repair_schema": REPAIR_SCHEMA,
            "description": (
                "Backfilled from observed project relationships. Endpoint "
                "types are wildcarded to preserve historical extracted "
                "evidence; later ontology governance may remap this predicate."
            ),
        },
    )
    result["inserted_missing_definitions"] = cast(CursorResult, inserted).rowcount or 0

    relaxed = session.execute(
        text(
            f"""
            WITH mismatched_definitions AS MATERIALIZED (
                SELECT d.id, count(*)::bigint AS mismatch_edges
                FROM entity_relationships r
                JOIN relationship_type_definitions d
                  ON d.project_id = r.project_id
                 AND d.tenant_id IS NOT DISTINCT FROM r.tenant_id
                 AND d.name = r.relationship_type
                 AND d.deprecated_at IS NULL
                JOIN entities f
                  ON f.id = r.from_entity_id
                 AND f.project_id = r.project_id
                 AND f.tenant_id IS NOT DISTINCT FROM r.tenant_id
                JOIN entities t
                  ON t.id = r.to_entity_id
                 AND t.project_id = r.project_id
                 AND t.tenant_id IS NOT DISTINCT FROM r.tenant_id
                WHERE r.project_id = :project_id
                  AND {_tenant_predicate("r")}
                  AND (
                    (d.from_entity_type != '*' AND d.from_entity_type != f.entity_type)
                    OR (d.to_entity_type != '*' AND d.to_entity_type != t.entity_type)
                  )
                GROUP BY d.id
            )
            UPDATE relationship_type_definitions d
            SET
                from_entity_type = '*',
                to_entity_type = '*',
                description = concat_ws(
                    E'\n\n',
                    nullif(d.description, ''),
                    :relaxed_description
                ),
                inference_policy = COALESCE(d.inference_policy, '{{}}'::jsonb)
                    || jsonb_build_object(
                        'schema', :repair_schema,
                        'endpoint_constraints_relaxed', true,
                        'endpoint_mismatch_edges_at_repair', m.mismatch_edges
                    ),
                updated_at = now()
            FROM mismatched_definitions m
            WHERE d.id = m.id
            """
        ),
        {
            **_project_params(project),
            "repair_schema": REPAIR_SCHEMA,
            "relaxed_description": (
                "Endpoint type constraints relaxed by observed-edge backfill "
                "because existing project relationships used this predicate "
                "across broader entity types."
            ),
        },
    )
    result["relaxed_existing_definitions"] = cast(CursorResult, relaxed).rowcount or 0
    result["after"] = relationship_type_definition_gap_summary(session, project)
    return result


def _tenant_predicate(alias: str) -> str:
    return (
        f"((CAST(:tenant_id AS uuid) IS NULL AND {alias}.tenant_id IS NULL) "
        f"OR {alias}.tenant_id = CAST(:tenant_id AS uuid))"
    )


def _project_params(project: Project) -> dict[str, Any]:
    return {"project_id": project.id, "tenant_id": project.tenant_id}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-id", required=True)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args(sys.argv[1:] if argv is None else argv)

    with Session(create_ontology_cli_engine()) as session:
        project = session.get(Project, uuid.UUID(args.project_id))
        if project is None:
            print(f"project {args.project_id} not found", file=sys.stderr)
            return 1
        summary = backfill_observed_relationship_type_definitions(
            session,
            project,
            apply=args.apply,
        )
        if args.apply:
            session.commit()
        print(json.dumps(summary, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
