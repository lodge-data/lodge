"""Tell another person's private items apart from rules on data a caller can read.

The in-app agent kept only a handful of tools for anyone who could not see every
access tuple of a project. One item in a colleague's My files was enough, so a
project administrator lost app building. Row security already hides such an item
whole. ``lodge_project_hides_only_private_items`` is true when that is all a
caller is missing: each unseen tuple asks only for the recipients of one shared
item, and no operation, field or column requirement uses it.

Revision ID: 0992_private_items_reader
Revises: 0991_slack_in_service
"""

from __future__ import annotations

from alembic import op

revision = "0992_private_items_reader"
down_revision = "0991_slack_in_service"
branch_labels = None
depends_on = None

_SIGNATURE = "public.lodge_project_hides_only_private_items(uuid)"
# Requirements on something the caller may otherwise read. Each names the project
# of the item it restricts.
_FINER_REQUIREMENTS = (
    ("lodge_private.operation_rule_contributions", "tuple_id"),
    ("lodge_private.history_operation_requirements", "tuple_id"),
    ("lodge_private.property_rule_contributions", "tuple_id"),
    ("lodge_private.access_field_sources", "tuple_id"),
    ("lodge_private.sealed_requirements", "tuple_id"),
    ("public.access_column_requirements", "access_tuple_id"),
    ("public.entity_restricted_properties", "access_tuple_id"),
)


def upgrade() -> None:
    finer = "\n              ".join(
        f"OR h.id IN (SELECT r.{column} FROM {table} r WHERE r.project_id = p_project)"
        for table, column in _FINER_REQUIREMENTS
    )
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute(
        f"""
        CREATE OR REPLACE FUNCTION {_SIGNATURE.replace("(uuid)", "(p_project uuid)")}
        RETURNS boolean LANGUAGE plpgsql STABLE SECURITY DEFINER
        SET search_path = pg_catalog, public, pg_temp AS $fn$
        DECLARE
            tenant uuid := NULLIF(current_setting('lodge.tenant_id', true), '')::uuid;
        BEGIN
            -- Everything visible, or a caller this project does not answer.
            IF public.lodge_project_unrestricted_access(p_project) THEN
                RETURN true;
            END IF;
            IF NOT public.lodge_has_access_principal() OR NOT EXISTS (
                SELECT 1 FROM public.projects WHERE id = p_project
                  AND (tenant_id IS NULL OR tenant_id IS NOT DISTINCT FROM tenant)
            ) THEN
                RETURN false;
            END IF;
            RETURN NOT EXISTS (
                WITH hidden AS MATERIALIZED (
                    SELECT t.id, t.scope_requirements, t.markings FROM public.access_tuples t
                    WHERE t.id IN (SELECT lodge_private.governing_tuple_ids(p_project))
                      AND NOT EXISTS (
                        SELECT 1 FROM public.principal_visible_tuples v
                        WHERE v.tuple_id = t.id AND (v.tenant_id IS NOT DISTINCT FROM tenant
                            OR (v.tenant_id IS NULL AND v.project_id IN (
                                SELECT id FROM public.projects WHERE tenant_id IS NULL)))
                          AND v.principal_kind =
                              NULLIF(current_setting('lodge.principal_kind', true), '')
                          AND v.principal_id =
                              NULLIF(current_setting('lodge.principal_id', true), ''))
                )
                SELECT 1 FROM hidden h
                WHERE cardinality(h.markings) > 0
                  OR jsonb_array_length(h.scope_requirements) = 0
                  -- "sharing_edit_" keys hold who may edit an item others can read.
                  OR EXISTS (
                    SELECT 1 FROM jsonb_array_elements(h.scope_requirements) s
                    WHERE NOT EXISTS (
                        SELECT 1 FROM public.access_dimensions d
                        WHERE d.id = (s.value ->> 'dimension_id')::uuid AND d.kind = 'scope'
                          AND d.key ~ '(^|/)sharing_[0-9a-f]{{32}}$'))
              {finer}
            );
        END
        $fn$
        """
    )
    op.execute(f"REVOKE ALL ON FUNCTION {_SIGNATURE} FROM PUBLIC")
    op.execute(
        f"""
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'lodge_app') THEN
                GRANT EXECUTE ON FUNCTION {_SIGNATURE} TO lodge_app;
            END IF;
        END $$
        """
    )


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute(f"DROP FUNCTION IF EXISTS {_SIGNATURE}")
