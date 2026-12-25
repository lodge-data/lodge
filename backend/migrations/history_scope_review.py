"""Dated evidence for retained history created before project access rules existed."""

import json

from sqlalchemy import create_engine, text
from sqlalchemy.pool import NullPool
from sqlmodel import Session

from backend.core.db.urls import owner_database_url


def original_project_scope(session: Session, project_id, created_at) -> dict:
    proof = dict(
        session.execute(
            text("""
        SELECT
            NOT EXISTS(SELECT 1 FROM lodge_private.legacy_access_sources s
                WHERE s.project_id=:project) AS no_legacy_scopes,
            NOT EXISTS(SELECT 1 FROM lodge_private.marking_retirement_evidence e
                WHERE e.project_id=:project AND e.source_kind='assignment') AS no_legacy_markings,
            NOT EXISTS(SELECT 1 FROM lodge_private.marking_source_provenance v
                JOIN lodge_private.steward_markings s ON s.id=v.source_id
                WHERE s.project_id=:project AND v.origin='column') AS no_legacy_columns,
            NOT EXISTS(SELECT 1 FROM lodge_private.steward_markings s
                WHERE s.project_id=:project AND s.created_at<=:created) AS no_prior_markings,
            NOT EXISTS(SELECT 1 FROM access_tuples t
                WHERE t.project_id=:project AND t.created_at<=:created) AS no_prior_tuples,
            NOT EXISTS(SELECT 1 FROM access_rules r
                WHERE r.project_id=:project AND r.created_at<=:created) AS no_prior_rules,
            CAST(:created AS text) AS original_created_at,
            (SELECT min(t.created_at)::text FROM access_tuples t
                WHERE t.project_id=:project) AS first_tuple_at,
            (SELECT min(r.created_at)::text FROM access_rules r
                WHERE r.project_id=:project) AS first_rule_at
    """),
            {"project": project_id, "created": created_at},
        )
        .mappings()
        .one()
    )
    proof["project_scope_verified"] = all(proof[key] for key in proof if key.startswith("no_"))
    return proof


def review_original_model_scopes() -> None:
    owner = create_engine(owner_database_url(), poolclass=NullPool)
    try:
        with Session(owner) as session:
            rows = session.execute(
                text(
                    "SELECT subject_kind,subject_id,project_id,original_created_at "
                    "FROM lodge_private.model_history_recovery "
                    "WHERE outcome<>'recovered' FOR UPDATE"
                )
            ).all()
            for row in rows:
                proof = original_project_scope(session, row.project_id, row.original_created_at)
                session.execute(
                    text(
                        "UPDATE lodge_private.model_history_recovery "
                        "SET scope_review=CAST(:proof AS jsonb) "
                        "WHERE subject_kind=:kind AND subject_id=:id"
                    ),
                    {"proof": json.dumps(proof), "kind": row.subject_kind, "id": row.subject_id},
                )
            session.commit()
    finally:
        owner.dispose()
