"""Behavioral gate for the migrated identifier-claim authorization triggers."""

from __future__ import annotations

import os
import uuid

import pytest
from sqlalchemy import create_engine, text
from sqlmodel import Session

from backend.core.io.postgres_copy import copy_insert_values
from backend.models.base import utcnow
from backend.models.knowledge.identity_resolution import EntityIdentifierClaim

_MIGRATION_DATABASE_URL = os.environ.get("LODGE_MIGRATION_TEST_DATABASE_URL")

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        not _MIGRATION_DATABASE_URL,
        reason="set LODGE_MIGRATION_TEST_DATABASE_URL to an isolated migrated database",
    ),
]


def test_statement_and_row_triggers_preserve_main_and_branch_assignments() -> None:
    assert _MIGRATION_DATABASE_URL is not None
    engine = create_engine(_MIGRATION_DATABASE_URL)
    ids = {
        name: uuid.uuid4() for name in ("user", "project", "branch", "entity", "namespace", "rule")
    }
    now = utcnow()
    with engine.connect() as connection:
        transaction = connection.begin()
        try:
            trigger_definition = connection.execute(
                text(
                    "SELECT pg_get_triggerdef(oid) FROM pg_trigger "
                    "WHERE tgname = 'trg_identifier_claims_insert_subject_assignments' "
                    "AND NOT tgisinternal"
                )
            ).scalar_one()
            assert "FOR EACH STATEMENT" in trigger_definition
            connection.execute(
                text(
                    """
                    INSERT INTO users (
                      id, email, display_name, force_password_change, created_at, updated_at
                    ) VALUES (:id, :email, 'Migration trigger', false, :now, :now)
                    """
                ),
                {"id": ids["user"], "email": f"trigger-{uuid.uuid4()}@test.invalid", "now": now},
            )
            connection.execute(
                text(
                    "INSERT INTO projects (id,name,owner_id,created_at,updated_at) "
                    "VALUES (:id,'Trigger project',:owner,:now,:now)"
                ),
                {"id": ids["project"], "owner": ids["user"], "now": now},
            )
            connection.execute(
                text(
                    "INSERT INTO project_branches "
                    "(id,project_id,name,status,created_at,updated_at) "
                    "VALUES (:id,:project,'Branch','active',:now,:now)"
                ),
                {"id": ids["branch"], "project": ids["project"], "now": now},
            )
            connection.execute(
                text(
                    "INSERT INTO entities "
                    "(id,project_id,entity_type,canonical_name,created_at,updated_at) "
                    "VALUES (:id,:project,'student','Student',:now,:now)"
                ),
                {"id": ids["entity"], "project": ids["project"], "now": now},
            )
            connection.execute(
                text(
                    "INSERT INTO identity_namespaces "
                    "(id,name,display_name,value_kind,active,created_at,updated_at) "
                    "VALUES (:id,'student_trigger','Student','string',true,:now,:now)"
                ),
                {"id": ids["namespace"], "now": now},
            )
            connection.execute(
                text(
                    """
                    INSERT INTO subject_identity_rules (
                      id, project_id, entity_type, source_kind, namespace_id,
                      namespace_name, active, created_by, created_at, updated_at
                    ) VALUES (
                      :id, :project, 'student', 'identifier_claim', :namespace,
                      'student_trigger', true, :user, :now, :now
                    )
                    """
                ),
                {
                    "id": ids["rule"],
                    "project": ids["project"],
                    "namespace": ids["namespace"],
                    "user": ids["user"],
                    "now": now,
                },
            )
            claims = [
                _claim(ids=ids, branch_id=None, claim_id=uuid.uuid4(), now=now),
                _claim(ids=ids, branch_id=ids["branch"], claim_id=uuid.uuid4(), now=now),
            ]
            with Session(connection) as session:
                copy_insert_values(
                    session,
                    table=EntityIdentifierClaim.__table__,
                    values=claims,
                )
                rows = session.execute(
                    text(
                        "SELECT project_branch_id, normalized_value "
                        "FROM subject_assignments ORDER BY project_branch_id NULLS FIRST"
                    )
                ).all()
                assert rows == [(None, "same"), (ids["branch"], "same")]

                session.execute(
                    text(
                        "UPDATE entity_identifier_claims SET normalized_value='branch-updated' "
                        "WHERE id=:id"
                    ),
                    {"id": claims[1]["id"]},
                )
                rows = session.execute(
                    text(
                        "SELECT project_branch_id, normalized_value "
                        "FROM subject_assignments ORDER BY project_branch_id NULLS FIRST"
                    )
                ).all()
                assert rows == [(None, "same"), (ids["branch"], "branch-updated")]

                session.execute(
                    text("DELETE FROM entity_identifier_claims WHERE id=:id"),
                    {"id": claims[0]["id"]},
                )
                rows = session.execute(
                    text("SELECT project_branch_id, normalized_value FROM subject_assignments")
                ).all()
                assert rows == [(ids["branch"], "branch-updated")]
        finally:
            transaction.rollback()
    engine.dispose()


def _claim(*, ids: dict[str, uuid.UUID], branch_id: uuid.UUID | None, claim_id: uuid.UUID, now):
    return {
        "id": claim_id,
        "created_at": now,
        "updated_at": now,
        "tenant_id": None,
        "project_id": ids["project"],
        "project_branch_id": branch_id,
        "entity_id": ids["entity"],
        "entity_type_name": "student",
        "namespace_id": ids["namespace"],
        "namespace_name": "student_trigger",
        "raw_value": "same",
        "normalized_value": "same",
        "confidence": 1.0,
        "validation_status": "valid",
        "metadata_json": {},
    }
