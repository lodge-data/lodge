"""Identifier-claim subject-assignment triggers, installed into a test transaction.

The test schema is built by ``create_all``, so it has none of the trigger
functions migrations define. These are the production definitions (migrations
0472 and 0504) and the triggers as migration 0603 leaves them, or as they were
before it (``install_claim_assignment_triggers(before_0603=True)``).
"""

from __future__ import annotations

import importlib

from sqlalchemy import text
from sqlmodel import Session

from backend.tests.support.owner_privileges import schema_owner

MIGRATION = importlib.import_module("backend.migrations.versions.0603_main_compaction_runs")

REBUILD_FUNCTION = """
CREATE OR REPLACE FUNCTION rebuild_identifier_claim_subject_assignments(
  claim_entity_id uuid, claim_namespace_id uuid, claim_project_id uuid,
  claim_tenant_id uuid, claim_entity_type text
)
 RETURNS void
 LANGUAGE plpgsql
AS $function$
        BEGIN
          IF claim_entity_id IS NULL THEN
            RETURN;
          END IF;
          DELETE FROM subject_assignments assignment
          USING subject_identity_rules rule
          WHERE assignment.rule_id = rule.id
            AND assignment.target_kind = 'entity'
            AND assignment.target_id = claim_entity_id
            AND rule.source_kind = 'identifier_claim'
            AND rule.namespace_id = claim_namespace_id;

          INSERT INTO subject_assignments (
            id, tenant_id, created_at, updated_at, project_id, project_branch_id,
            target_kind, target_id, namespace_id, namespace_name,
            normalized_value, origin, rule_id
          )
          SELECT DISTINCT ON (
            rule.id, claim.normalized_value, claim.project_branch_id
          )
            gen_random_uuid(), rule.tenant_id, now(), now(), rule.project_id,
            claim.project_branch_id, 'entity', claim_entity_id,
            rule.namespace_id, rule.namespace_name, claim.normalized_value,
            'rule', rule.id
          FROM subject_identity_rules rule
          JOIN entity_identifier_claims claim
            ON claim.project_id = rule.project_id
           AND claim.tenant_id IS NOT DISTINCT FROM rule.tenant_id
           AND claim.entity_id = claim_entity_id
           AND claim.entity_type_name = rule.entity_type
           AND claim.namespace_id = rule.namespace_id
           AND claim.revoked_at IS NULL
           AND claim.validation_status = 'valid'
          WHERE rule.project_id = claim_project_id
            AND rule.tenant_id IS NOT DISTINCT FROM claim_tenant_id
            AND rule.entity_type = claim_entity_type
            AND rule.source_kind = 'identifier_claim'
            AND rule.namespace_id = claim_namespace_id
            AND rule.active IS TRUE
          ORDER BY rule.id, claim.normalized_value, claim.project_branch_id,
            claim.created_at DESC, claim.id DESC
          ON CONFLICT (
            target_kind, target_id, namespace_id, normalized_value, project_branch_id
          )
          DO NOTHING;
        END;
        $function$;
"""

SYNC_FUNCTION = """
CREATE OR REPLACE FUNCTION sync_identifier_claim_subject_assignments()
RETURNS trigger LANGUAGE plpgsql AS $function$
BEGIN
  IF TG_OP IN ('UPDATE', 'DELETE') THEN
    PERFORM rebuild_identifier_claim_subject_assignments(
      OLD.entity_id, OLD.namespace_id, OLD.project_id,
      OLD.tenant_id, OLD.entity_type_name
    );
  END IF;
  IF TG_OP IN ('INSERT', 'UPDATE') THEN
    PERFORM rebuild_identifier_claim_subject_assignments(
      NEW.entity_id, NEW.namespace_id, NEW.project_id,
      NEW.tenant_id, NEW.entity_type_name
    );
  END IF;
  IF TG_OP = 'DELETE' THEN
    RETURN OLD;
  END IF;
  RETURN NEW;
END;
$function$;
"""


def install_claim_assignment_triggers(session: Session, *, before_0603: bool = False) -> None:
    # Functions and triggers are schema objects; the owner installs them.
    with schema_owner(session):
        session.execute(text(REBUILD_FUNCTION))
        session.execute(text(SYNC_FUNCTION))
        session.execute(
            text(MIGRATION.CLAIM_TRIGGERS_DOWN if before_0603 else MIGRATION.CLAIM_TRIGGERS)
        )


def rebuild_assignments(session: Session, project_id: object) -> None:
    """Derive every claim's subject assignments, as the insert trigger does."""

    session.execute(
        text(
            "SELECT rebuild_identifier_claim_subject_assignments("
            "entity_id, namespace_id, project_id, tenant_id, entity_type_name) "
            "FROM (SELECT DISTINCT entity_id, namespace_id, project_id, tenant_id, "
            "entity_type_name FROM entity_identifier_claims WHERE project_id = :project) claims"
        ),
        {"project": project_id},
    )


__all__ = ["install_claim_assignment_triggers", "rebuild_assignments"]
