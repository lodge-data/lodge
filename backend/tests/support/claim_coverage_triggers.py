"""Claim-coverage generation triggers, installed into a test transaction.

``create_all`` builds none of them. These are the triggers migration 0507
creates, calling the bump functions as migration 0613 leaves them, or as they
were before it (``live_projects_only=False``).
"""

from __future__ import annotations

import importlib

from sqlalchemy import text
from sqlmodel import Session

from backend.tests.support.owner_privileges import schema_owner

TRIGGERS = importlib.import_module(
    "backend.migrations.versions.0507_resolution_claim_coverage_certificates"
)
FUNCTIONS = importlib.import_module(
    "backend.migrations.versions.0613_claim_coverage_skips_deleted_projects"
)


def install_claim_coverage_triggers(session: Session, *, live_projects_only: bool = True) -> None:
    statements = [
        "CREATE SEQUENCE IF NOT EXISTS resolution_claim_coverage_generation_seq AS bigint",
        FUNCTIONS.coverage_functions(live_projects_only=live_projects_only),
    ]
    for table in TRIGGERS._INPUT_TABLES:
        statements += [
            f"DROP TRIGGER IF EXISTS trg_{table}_claim_coverage_insert ON {table}",
            f"DROP TRIGGER IF EXISTS trg_{table}_claim_coverage_delete ON {table}",
            f"CREATE TRIGGER trg_{table}_claim_coverage_insert AFTER INSERT ON {table} "
            "REFERENCING NEW TABLE AS new_claim_coverage_rows FOR EACH STATEMENT "
            "EXECUTE FUNCTION bump_resolution_claim_coverage_generation_new()",
            f"CREATE TRIGGER trg_{table}_claim_coverage_delete AFTER DELETE ON {table} "
            "REFERENCING OLD TABLE AS old_claim_coverage_rows FOR EACH STATEMENT "
            "EXECUTE FUNCTION bump_resolution_claim_coverage_generation_old()",
        ]
    for table in TRIGGERS._STATEMENT_UPDATE_TABLES:
        statements.append(f"DROP TRIGGER IF EXISTS trg_{table}_claim_coverage_update ON {table}")
        statements.append(
            f"CREATE TRIGGER trg_{table}_claim_coverage_update AFTER UPDATE ON {table} "
            "REFERENCING OLD TABLE AS old_claim_coverage_rows "
            "NEW TABLE AS new_claim_coverage_rows FOR EACH STATEMENT "
            "EXECUTE FUNCTION bump_resolution_claim_coverage_generation_update()"
        )
    statements.append(
        "DROP TRIGGER IF EXISTS trg_ontology_projection_runs_claim_coverage_update "
        "ON ontology_projection_runs"
    )
    statements.append(
        "CREATE TRIGGER trg_ontology_projection_runs_claim_coverage_update "
        "AFTER UPDATE OF project_id, project_branch_id ON ontology_projection_runs "
        "FOR EACH ROW WHEN (OLD.project_id IS DISTINCT FROM NEW.project_id "
        "OR OLD.project_branch_id IS DISTINCT FROM NEW.project_branch_id) "
        "EXECUTE FUNCTION bump_resolution_claim_coverage_generation_projection_update()"
    )
    # Functions and triggers are schema objects; the owner installs them.
    with schema_owner(session):
        session.execute(text(";\n".join(statements)))


__all__ = ["install_claim_coverage_triggers"]
