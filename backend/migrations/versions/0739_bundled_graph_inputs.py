"""Preserve bundled relationship inputs in operation graphs and saved history."""

import re
from pathlib import Path

from alembic import op

from backend.core.ontology.branch_visibility import main_owned_sql
from backend.core.ontology.logical_relationships import network_relationships_sql
from backend.core.ontology.relationship_access_sql import network_relationship_access_sql

revision = "0739"
down_revision = "0738"
branch_labels = None
depends_on = None


def _source(sql: str) -> str:
    return (
        sql.replace(":project_id", "p_project")
        .replace(":tenant_id", "(SELECT tenant_id FROM public.projects WHERE id=p_project)")
        .replace(":current_project_branch_id", "p_branch")
        .replace(":relationship_ids", "p_ids")
        .replace(":frontier_ids", "p_frontier")
        .replace(":direction", "p_direction")
    )


def upgrade() -> None:
    access = _source(network_relationship_access_sql(owner_side=True))
    op.execute(f"""
        CREATE FUNCTION lodge_private.history_relationship_sources(
            p_project uuid,p_ids uuid[],p_branch uuid
        ) RETURNS TABLE(id uuid,project_id uuid,tenant_id uuid,access_tuple_id uuid)
        LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
            SELECT r.id,p.id,p.tenant_id,public.lodge_combine_access_tuples(p.id,r.requirements)
            FROM ({access}) r JOIN public.projects p ON p.id=p_project
        $fn$;
        REVOKE ALL ON FUNCTION lodge_private.history_relationship_sources(uuid,uuid[],uuid)
        FROM PUBLIC;
    """)
    logical_record = re.sub(
        r"\bp_ids\b",
        "ARRAY[p_id]",
        _source(network_relationships_sql(bounded_ids=True, owner_side=True)).replace(
            "p_branch", "NULL::uuid"
        ),
    )
    record_access = re.sub(r"\bp_ids\b", "ARRAY[p_id]", access.replace("p_branch", "NULL::uuid"))
    physical_main = main_owned_sql("physical", table="entity_relationships")
    bundle_main = main_owned_sql("b", table="tabular_relationship_bundles")
    op.execute(f"""
        CREATE FUNCTION lodge_private.aggregate_relationship_record(p_project uuid,p_id uuid)
        RETURNS jsonb LANGUAGE sql SECURITY DEFINER
        SET search_path=pg_catalog,public,pg_temp AS $fn$
            SELECT coalesce((SELECT to_jsonb(physical) FROM public.entity_relationships physical
                WHERE physical.id=p_id AND physical.project_id=p_project AND {physical_main}),
                (SELECT to_jsonb(r)||jsonb_build_object('access_tuple_id',
                    public.lodge_combine_access_tuples(p_project,a.requirements))
                 FROM ({logical_record}) r JOIN ({record_access}) a ON a.id=r.id))
        $fn$;
        CREATE FUNCTION lodge_private.aggregate_relationship_bundles(p_project uuid,p_id uuid)
        RETURNS jsonb LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path=pg_catalog,public,pg_temp AS $fn$
            SELECT coalesce(jsonb_agg(to_jsonb(b) ORDER BY b.branch_scope_id,b.bundle_id),
                '[]'::jsonb)
            FROM public.tabular_relationship_bundles b WHERE b.project_id=p_project
                AND b.relationship_ids @> ARRAY[p_id] AND {bundle_main}
        $fn$;
        REVOKE ALL ON FUNCTION lodge_private.aggregate_relationship_record(uuid,uuid) FROM PUBLIC;
        REVOKE ALL ON FUNCTION lodge_private.aggregate_relationship_bundles(uuid,uuid) FROM PUBLIC;
    """)
    folder = Path(__file__).parents[1] / "sql"
    for name in (
        "0739_bundled_physical_access.sql",
        "0739_bundled_history_capture.sql",
        "0739_bundled_history_propagation.sql",
        "0739_bundled_aggregate_reads.sql",
    ):
        op.execute((folder / name).read_text())
    logical = _source(network_relationships_sql(incident=True))
    op.execute(f"""
        CREATE OR REPLACE FUNCTION lodge_graph_input_complete(
            p_project uuid,p_frontier uuid[],p_visible uuid[],p_direction text,
            p_types text[],p_statuses text[],p_branch uuid
        ) RETURNS boolean LANGUAGE plpgsql STABLE SECURITY DEFINER
        SET search_path=pg_catalog,public,pg_temp AS $fn$
        BEGIN
            IF NOT public.lodge_has_access_principal()
               OR p_direction NOT IN ('outgoing','incoming','both')
               OR NOT EXISTS(SELECT 1 FROM public.projects p WHERE p.id=p_project
                 AND (p.tenant_id IS NULL OR p.tenant_id=
                    nullif(current_setting('lodge.tenant_id',true),'')::uuid)) THEN
                RETURN false;
            END IF;
            RETURN NOT EXISTS(SELECT 1 FROM ({logical}) r
                WHERE r.review_status=ANY(p_statuses)
                  AND (p_types IS NULL OR r.relationship_type=ANY(p_types))
                  AND ((p_direction IN ('outgoing','both') AND r.from_entity_id=ANY(p_frontier))
                    OR (p_direction IN ('incoming','both') AND r.to_entity_id=ANY(p_frontier)))
                  AND NOT r.id=ANY(p_visible));
        END
        $fn$;
    """)


def downgrade() -> None:
    raise RuntimeError("Captured bundled graph requirements cannot be discarded")
