"""A person's save on a branch stops waiting for the project's background work.

0971 freed saves on Main from the project access lock (``hashtextextended(
project, 1963)``), which a source refresh holds for its whole transaction. A
branch save kept it, because the first edit of a record copies the record's
access to the working copy, and copying its restricted fields took that lock.
In a project whose sheets refresh every few minutes, moving a card on a branch
took 43 seconds.

The copy depends on one thing: the restricted fields of that one record must not
change until the save commits. It now shares that record's lock (1964, the one
0971 introduced) and projects only the working copy, leaving Main's row alone.
Whoever changes a record's restricted fields takes the same lock exclusively
before looking for its copies. So a save that started first is waited for and its
copy is then found, and a save that starts second reads the new fields.

The new copy was also hidden until the access worker classified it, and the
worker waits for the same refresh. The copy shares Main's requirement from the
start, so it now stays visible unless a rule reads something the save changed.

Both functions are patched in place, as 0908 and 0971 did, so earlier patches to
them are kept.

Revision ID: 0984_branch_save_locks
Revises: 0983_linked_project_read_fence
"""

from __future__ import annotations

from alembic import op

revision = "0984_branch_save_locks"
down_revision = "0983_linked_project_read_fence"
branch_labels = None
depends_on = None

_INHERIT_FUNCTION = "lodge_private.inherit_branch_property_access()"
_INHERIT_PROJECT = (
    "    PERFORM lodge_private.refresh_property_projection("
    "NEW.project_id, NEW.resource_kind, logical_id);\n"
)
_INHERIT_RECORD = (
    "    IF NEW.resource_kind <> 'datatable'\n"
    "            AND lodge_private.shares_access_inputs(NEW.project_id) THEN\n"
    "        PERFORM lodge_private.project_working_copy("
    "NEW.project_id, NEW.resource_kind, logical_id, NEW.resource_id);\n"
    "        RETURN NULL;\n"
    "    END IF;\n" + _INHERIT_PROJECT
)

_REFRESH_FUNCTION = "lodge_private.refresh_property_projection(uuid,text,uuid)"
_REFRESH_PROJECT = "    PERFORM pg_advisory_xact_lock(hashtextextended(p_project::text, 1963));\n"
_REFRESH_RECORD = _REFRESH_PROJECT + (
    "    -- A save that copies this record to a branch shares this lock.\n"
    "    PERFORM pg_advisory_xact_lock(hashtextextended(p_kind || ':' || p_id::text, 1964));\n"
)

_PROJECT_WORKING_COPY = """
-- The restricted fields of one new working copy, for a save that shares the
-- project's access rules. The record's shared lock keeps its field requirements
-- as read here until the save commits.
CREATE OR REPLACE FUNCTION lodge_private.project_working_copy(
    p_project uuid, p_kind text, p_logical uuid, p_copy uuid
) RETURNS void
LANGUAGE plpgsql SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    combined uuid;
    source_row jsonb;
    copy_row jsonb;
BEGIN
    PERFORM pg_advisory_xact_lock_shared(
        hashtextextended(p_kind || ':' || p_logical::text, 1964));
    PERFORM lodge_private.project_property_values(p_project, p_kind, p_copy);
    SELECT public.lodge_combine_access_tuples(p_project, array_agg(tuple_id)) INTO combined
    FROM lodge_private.access_field_sources
    WHERE project_id = p_project AND target_kind = p_kind AND target_id = p_logical;
    IF combined IS NOT NULL THEN
        PERFORM lodge_private.refresh_history_access(
            p_kind, p_copy, p_payload_extra => ARRAY[combined]);
    END IF;
    -- Inserting the copy held it as a new record. It keeps Main's requirement
    -- through the logical record, so a rule that reads the same inputs from
    -- both decides nothing new and its hold is lifted. An edit later in this
    -- save that such a rule reads holds the copy again.
    EXECUTE format('SELECT to_jsonb(r) FROM public.%I r WHERE r.project_id = $1 AND r.id = $2',
        lodge_private.access_asset_table(p_kind)) INTO source_row USING p_project, p_logical;
    EXECUTE format('SELECT to_jsonb(r) FROM public.%I r WHERE r.project_id = $1 AND r.id = $2',
        lodge_private.access_asset_table(p_kind)) INTO copy_row USING p_project, p_copy;
    IF source_row IS NULL OR copy_row IS NULL OR EXISTS (
        (SELECT property_name, value FROM public.entity_restricted_properties
          WHERE project_id = p_project AND p_copy IN (entity_id, relationship_id)
         EXCEPT
         SELECT property_name, value FROM public.entity_restricted_properties
          WHERE project_id = p_project AND p_logical IN (entity_id, relationship_id))
        UNION ALL
        (SELECT property_name, value FROM public.entity_restricted_properties
          WHERE project_id = p_project AND p_logical IN (entity_id, relationship_id)
         EXCEPT
         SELECT property_name, value FROM public.entity_restricted_properties
          WHERE project_id = p_project AND p_copy IN (entity_id, relationship_id))
    ) THEN
        RETURN;
    END IF;
    copy_row := copy_row || jsonb_build_object(
        'id', source_row->'id', 'project_branch_id', source_row->'project_branch_id');
    DELETE FROM lodge_private.access_record_holds h USING public.access_rules r
    WHERE h.project_id = p_project AND h.target_kind = p_kind AND h.instance_id = p_copy
      AND h.source_kind = 'rule' AND h.writer_xact = pg_current_xact_id()
      AND r.id = h.rule_id AND r.project_id = p_project
      AND NOT jsonb_path_exists(r.definition,
          '$.** ? (@.source == "identifier" || @.path[0] == "project_branch_id" || @.path[0] == "id")')
      AND NOT lodge_private.hold_reads_change(r.definition, p_kind, source_row, copy_row);
END
$fn$;
REVOKE ALL ON FUNCTION lodge_private.project_working_copy(uuid, text, uuid, uuid) FROM PUBLIC;
"""


def _replace_once(function: str, before: str, after: str) -> None:
    op.execute(
        f"""
        DO $patch$
        DECLARE definition text;
        BEGIN
            definition:=pg_get_functiondef('{function}'::regprocedure);
            IF (length(definition)-length(replace(definition,$before${before}$before$,'')))
                    <> length($before${before}$before$) THEN
                RAISE EXCEPTION 'Canonical definition of {function} changed';
            END IF;
            EXECUTE replace(definition,$before${before}$before$,$after${after}$after$);
        END
        $patch$;
        """
    )


def upgrade() -> None:
    op.execute(_PROJECT_WORKING_COPY)
    _replace_once(_REFRESH_FUNCTION, _REFRESH_PROJECT, _REFRESH_RECORD)
    _replace_once(_INHERIT_FUNCTION, _INHERIT_PROJECT, _INHERIT_RECORD)


def downgrade() -> None:
    _replace_once(_INHERIT_FUNCTION, _INHERIT_RECORD, _INHERIT_PROJECT)
    _replace_once(_REFRESH_FUNCTION, _REFRESH_RECORD, _REFRESH_PROJECT)
    op.execute("DROP FUNCTION lodge_private.project_working_copy(uuid, text, uuid, uuid)")
