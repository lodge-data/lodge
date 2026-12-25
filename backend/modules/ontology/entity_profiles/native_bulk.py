"""PostgreSQL-native deterministic entity-profile consolidation."""

# The SQL is deliberately kept readable; wrapping every SQL expression would
# obscure the grouped query plan and make review harder.
# ruff: noqa: E501

from __future__ import annotations

import uuid
from collections.abc import Callable
from time import perf_counter

from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.branch_visibility import same_scope_sql
from backend.modules.ontology.entity_profiles.native_digest_sql import PROFILE_DIGEST_CTES
from backend.modules.ontology.entity_profiles.native_execution import (
    execute_profile_statement,
    retry_profile_page,
)
from backend.modules.ontology.entity_profiles.native_staging import (
    stage_profile_sources,
    stage_profile_state,
)
from backend.modules.ontology.entity_profiles.shared import (
    MAX_CLAIM_FINGERPRINT_PREVIEW,
    MAX_CLAIM_GROUPS,
    MAX_PROFILE_PROPERTIES,
    EntityProfileMaterializationSummary,
)

_PROFILE_PROPERTY_LIMIT = MAX_PROFILE_PROPERTIES
_CLAIM_GROUP_LIMIT = MAX_CLAIM_GROUPS
_CLAIM_FINGERPRINT_PREVIEW_LIMIT = MAX_CLAIM_FINGERPRINT_PREVIEW
ProfileStageRecorder = Callable[[str, float, int | None], None]


def materialize_profiles_set_based(
    session: Session,
    entity_ids: list[uuid.UUID],
    *,
    actor_id: uuid.UUID | None = None,
    stage_recorder: ProfileStageRecorder | None = None,
    stage_timer: Callable[[], float] = perf_counter,
) -> EntityProfileMaterializationSummary:
    """Consolidate one bounded page without losing concurrent profile edits."""
    return retry_profile_page(
        session,
        lambda: _materialize_profile_page(
            session,
            entity_ids,
            actor_id=actor_id,
            stage_recorder=stage_recorder,
            stage_timer=stage_timer,
        ),
    )


def _materialize_profile_page(
    session: Session,
    entity_ids: list[uuid.UUID],
    *,
    actor_id: uuid.UUID | None,
    stage_recorder: ProfileStageRecorder | None,
    stage_timer: Callable[[], float],
) -> EntityProfileMaterializationSummary:
    """Consolidate one bounded page without hydrating entities or sources."""

    if not entity_ids:
        return EntityProfileMaterializationSummary(0, 0, 0, 0)
    if session.get_bind().dialect.name != "postgresql":
        raise RuntimeError("native profile consolidation requires PostgreSQL")
    requested_ids = list(dict.fromkeys(entity_ids))
    # Give PostgreSQL an exact cardinality for the page. An ANY(array)
    # parameter is deliberately opaque to the planner (it estimates a few
    # rows), which was the root of the nested-loop rollup catastrophe. This
    # session-local relation is bulk-loaded and analyzed once per page; it is
    # not a per-entity operation.
    stage_started = stage_timer()
    params = stage_profile_sources(session, requested_ids)
    if stage_recorder is not None:
        stage_recorder("entity_profiles.stage_sources", stage_started, len(requested_ids))
    stage_started = stage_timer()
    same_branch = same_scope_sql(
        "ep.project_branch_id",
        "e.project_branch_id",
        left_table="entity_profiles",
        right_table="entities",
    )
    from backend.modules.ontology.entity_profiles.protected_aliases import update_profile_aliases

    update_profile_aliases(session, requested_ids, actor_id, same_branch)
    if stage_recorder is not None:
        stage_recorder("entity_profiles.alias_update", stage_started, len(requested_ids))
    stage_started = stage_timer()
    stage_profile_state(session)
    if stage_recorder is not None:
        stage_recorder("entity_profiles.stage_state", stage_started, len(requested_ids))
    statement = text(
        f"""
        WITH requested AS (
            SELECT id FROM profile_requested_ids
        ), selected AS MATERIALIZED (
            SELECT * FROM profile_entities
        ), property_totals AS (
            SELECT s.id, count(*) AS total_count
            FROM selected s
            CROSS JOIN LATERAL jsonb_object_keys(
              CASE WHEN jsonb_typeof(s.properties::jsonb) = 'object'
                   THEN s.properties::jsonb ELSE '{{}}'::jsonb END
            ) AS keys(key)
            -- Names under the reserved prefix (reserved_properties) are Lodge's own.
            WHERE left(keys.key, 8) <> '__lodge_'
            GROUP BY s.id
        ), props AS (
            SELECT s.id,
              COALESCE(jsonb_object_agg(p.key, p.value ORDER BY p.key COLLATE "C")
                FILTER (WHERE p.key IS NOT NULL), '{{}}'::jsonb) AS value
            FROM selected s
            LEFT JOIN LATERAL (
              SELECT key, value FROM jsonb_each(
                CASE WHEN jsonb_typeof(s.properties::jsonb) = 'object'
                     THEN s.properties::jsonb ELSE '{{}}'::jsonb END
              ) WHERE left(key, 8) <> '__lodge_'
                ORDER BY key COLLATE "C" LIMIT {_PROFILE_PROPERTY_LIMIT}
            ) p ON true
            GROUP BY s.id
        ), scoped_property_rows AS (
            SELECT entity_id, id, property_name, value_fingerprint, source_kind,
                   source_id, status, confidence, updated_at, created_at, projection_run_id
            FROM profile_property_rows
        ), scoped_tabular_rows AS (
            SELECT entity_id, id, mapping_id, row_key, updated_at, created_at, projection_run_id
            FROM profile_tabular_rows
        ), scoped_document_rows AS (
            SELECT entity_id, id, document_id, mention_count, updated_at, created_at, projection_run_id
            FROM profile_document_rows
        ), scoped_source_rows AS (
            SELECT canonical_entity_id, id, source_asset_kind, source_asset_id,
                   contribution_key, status, updated_at, created_at, projection_run_id
            FROM profile_source_rows
        ), all_sources AS (
            SELECT p.entity_id, p.id, 'property' AS section, p.source_kind, p.status,
                   p.projection_run_id, COALESCE(p.updated_at, p.created_at) AS recorded_at
            FROM scoped_property_rows p
            UNION ALL
            SELECT c.entity_id, c.id, 'tabular', 'datatable', NULL,
                   c.projection_run_id, COALESCE(c.updated_at, c.created_at)
            FROM scoped_tabular_rows c
            UNION ALL
            SELECT d.entity_id, d.id, 'document', 'document', NULL,
                   d.projection_run_id, COALESCE(d.updated_at, d.created_at)
            FROM scoped_document_rows d
            UNION ALL
            SELECT o.canonical_entity_id, o.id, 'source', o.source_asset_kind, o.status,
                   o.projection_run_id, COALESCE(o.updated_at, o.created_at)
            FROM scoped_source_rows o
        ), source_stats AS (
            SELECT entity_id,
              count(*) FILTER (WHERE section = 'property' AND status = 'active') property_count,
              count(*) FILTER (WHERE section = 'tabular') tabular_count,
              count(*) FILTER (WHERE section = 'document') document_count,
              count(*) FILTER (WHERE section = 'source') source_count,
              count(DISTINCT projection_run_id)
                FILTER (WHERE projection_run_id IS NOT NULL) projection_runs,
              max(recorded_at) max_source_at
            FROM all_sources GROUP BY entity_id
        ), source_kind_counts AS (
            SELECT entity_id, source_kind, count(*) value
            FROM all_sources WHERE section IN ('property', 'source')
            GROUP BY entity_id, source_kind
        ), source_kinds AS (
            SELECT entity_id, jsonb_object_agg(source_kind, value ORDER BY source_kind COLLATE "C") value
            FROM source_kind_counts GROUP BY entity_id
        ), latest_projection AS (
            SELECT DISTINCT ON (entity_id) entity_id, projection_run_id
            FROM all_sources WHERE projection_run_id IS NOT NULL
            ORDER BY entity_id, recorded_at DESC, id DESC
        ), source_counts AS (
            SELECT s.id,
              jsonb_build_object(
                'property_provenance', COALESCE(st.property_count, 0),
                'tabular_contributions', COALESCE(st.tabular_count, 0),
                'document_contributions', COALESCE(st.document_count, 0),
                'source_contributions', COALESCE(st.source_count, 0),
                'source_kinds', COALESCE(sk.value, '{{}}'::jsonb),
                'projection_runs', COALESCE(st.projection_runs, 0)
              ) value,
              CASE WHEN st.max_source_at IS NULL OR s.updated_at >= st.max_source_at
                   THEN s.updated_at ELSE st.max_source_at END last_source_at,
              lp.projection_run_id
            FROM selected s
            LEFT JOIN source_stats st ON st.entity_id = s.id
            LEFT JOIN source_kinds sk ON sk.entity_id = s.id
            LEFT JOIN latest_projection lp ON lp.entity_id = s.id
        ), effective_props AS MATERIALIZED (
            -- An override for a property shown from the entity's own dated
            -- history (named in _native_shadows) is stale and is not applied;
            -- see entity_profiles.service._without_shadowed_property_overrides.
            SELECT p.id, p.value || CASE
              WHEN jsonb_typeof(ep.user_overrides->'properties') = 'object'
                THEN (ep.user_overrides->'properties') - ARRAY(
                  SELECT jsonb_array_elements_text(
                    CASE WHEN jsonb_typeof(s.properties::jsonb->'_native_shadows') = 'array'
                         THEN s.properties::jsonb->'_native_shadows' ELSE '[]'::jsonb END
                  )
                )
              ELSE '{{}}'::jsonb
            END value
            FROM props p
            JOIN selected s ON s.id = p.id
            LEFT JOIN profile_existing ep ON ep.entity_id = p.id
        ), before_states AS MATERIALIZED (
            SELECT ep.entity_id, ep.source_fingerprint, ep.user_overrides,
              ep.action_writeback, ep.user_override_fields, ep.last_user_edit_at
            FROM profile_existing ep
        ), property_rows_with_kind_counts AS (
            SELECT p.*,
              count(*) FILTER (WHERE p.status = 'active') OVER (
                PARTITION BY p.entity_id, p.property_name, p.source_kind
              ) active_kind_count
            FROM scoped_property_rows p
        ), property_claim_stats AS (
            SELECT entity_id, property_name,
              count(*) FILTER (WHERE status = 'active') evidence_count,
              jsonb_agg(DISTINCT source_kind COLLATE "C" ORDER BY source_kind COLLATE "C")
                FILTER (WHERE status = 'active' AND source_kind IS NOT NULL) source_kinds,
              jsonb_object_agg(
                DISTINCT source_kind COLLATE "C", active_kind_count
                ORDER BY source_kind COLLATE "C", active_kind_count
              )
                FILTER (WHERE status = 'active' AND source_kind IS NOT NULL) source_counts,
              jsonb_agg(DISTINCT status COLLATE "C" ORDER BY status COLLATE "C")
                FILTER (WHERE status IS NOT NULL) statuses,
              max(COALESCE(updated_at, created_at)) latest_recorded_at,
              max(confidence) FILTER (WHERE status = 'active') confidence
            FROM property_rows_with_kind_counts
            GROUP BY entity_id, property_name
        ), property_summary_rows AS (
            SELECT entity_id, property_name,
              count(*) evidence_count,
              -- Active rows only, as in claims.property_provenance_summaries:
              -- a superseded value is history, not a disagreeing source.
              count(DISTINCT value_fingerprint) FILTER (WHERE status = 'active')
                value_fingerprint_count,
              jsonb_agg(DISTINCT source_kind COLLATE "C" ORDER BY source_kind COLLATE "C")
                FILTER (WHERE source_kind IS NOT NULL) source_kinds,
              jsonb_agg(DISTINCT status COLLATE "C" ORDER BY status COLLATE "C")
                FILTER (WHERE status IS NOT NULL) statuses,
              max(created_at) latest_recorded_at
            FROM scoped_property_rows
            GROUP BY entity_id, property_name
        ), property_summaries AS (
            SELECT entity_id,
              jsonb_object_agg(property_name, jsonb_build_object(
                'property_name', property_name,
                'evidence_count', evidence_count,
                'source_kinds', COALESCE(source_kinds, '[]'::jsonb),
                'has_conflict', value_fingerprint_count > 1,
                'statuses', COALESCE(statuses, '[]'::jsonb),
                'latest_recorded_at', CASE WHEN latest_recorded_at IS NULL
                  THEN NULL
                  ELSE CASE WHEN pg_typeof(
                    (SELECT recorded_at FROM all_sources LIMIT 0)
                  ) = 'timestamp with time zone'::regtype
                    THEN public.lodge_profile_timestamptz_text(
                      latest_recorded_at::timestamptz
                    )
                    ELSE public.lodge_profile_timestamp_text(latest_recorded_at::timestamp)
                  END
                END
              ) ORDER BY property_name COLLATE "C") value
            FROM property_summary_rows
            GROUP BY entity_id
        ), distinct_property_fingerprints AS (
            SELECT DISTINCT entity_id, property_name, value_fingerprint
            FROM scoped_property_rows
            WHERE status = 'active' AND value_fingerprint IS NOT NULL
        ), ranked_property_fingerprints AS (
            SELECT entity_id, property_name, value_fingerprint,
              row_number() OVER (
                PARTITION BY entity_id, property_name
                ORDER BY value_fingerprint COLLATE "C"
              ) ordinal,
              count(*) OVER (
                PARTITION BY entity_id, property_name
              ) value_fingerprint_count
            FROM distinct_property_fingerprints
        ), property_fingerprint_rollups AS (
            SELECT entity_id, property_name,
              max(value_fingerprint_count) value_fingerprint_count,
              jsonb_agg(value_fingerprint ORDER BY value_fingerprint COLLATE "C")
                FILTER (WHERE ordinal <= {_CLAIM_FINGERPRINT_PREVIEW_LIMIT}) value_fingerprints
            FROM ranked_property_fingerprints
            GROUP BY entity_id, property_name
        ), property_claim_rollups AS (
            SELECT ps.entity_id, ps.property_name, ps.evidence_count, ps.source_kinds,
              ps.source_counts, ps.statuses, ps.latest_recorded_at, ps.confidence,
              pf.value_fingerprint_count, pf.value_fingerprints
            FROM property_claim_stats ps
            LEFT JOIN property_fingerprint_rollups pf
              ON pf.entity_id = ps.entity_id AND pf.property_name = ps.property_name
        ), provenance_property_names AS (
            SELECT DISTINCT entity_id, property_name
            FROM scoped_property_rows
        ), claim_names AS (
            -- These branches are disjoint, so UNION ALL avoids sorting every
            -- provenance-backed property merely to remove names already
            -- present in the entity JSON.
            SELECT s.id, 'canonical_name'::text property_name FROM selected s
            UNION ALL SELECT s.id, 'context_summary'::text FROM selected s
            UNION ALL
            SELECT p.id, k.key FROM effective_props p
              CROSS JOIN LATERAL jsonb_object_keys(p.value) k(key)
              WHERE k.key NOT IN ('canonical_name', 'context_summary')
            UNION ALL
            SELECT pn.entity_id, pn.property_name FROM provenance_property_names pn
              LEFT JOIN effective_props ep ON ep.id = pn.entity_id
              WHERE pn.property_name NOT IN ('canonical_name', 'context_summary')
                AND NOT COALESCE(ep.value ? pn.property_name, false)
        ), ranked_claim_names AS (
            SELECT id, property_name,
              row_number() OVER (PARTITION BY id ORDER BY property_name COLLATE "C") ordinal,
              count(*) OVER (PARTITION BY id) total_count
            FROM claim_names
        ), selected_claim_names AS (
            SELECT * FROM ranked_claim_names WHERE ordinal <= {_CLAIM_GROUP_LIMIT}
        ), claims AS (
            SELECT n.id, n.property_name, n.total_count,
              jsonb_build_object(
                'property_name', n.property_name,
                'current_value', CASE n.property_name
                  WHEN 'canonical_name' THEN to_jsonb(s.canonical_name)
                  WHEN 'context_summary' THEN to_jsonb(COALESCE(s.context_summary, ''))
                  ELSE COALESCE(ep.value->n.property_name, 'null'::jsonb) END,
                'evidence_count', COALESCE(pr.evidence_count, 0),
                'source_kinds', COALESCE(pr.source_kinds, '[]'::jsonb),
                'source_counts', COALESCE(pr.source_counts, '{{}}'::jsonb),
                'value_fingerprints', COALESCE(pr.value_fingerprints, '[]'::jsonb),
                'value_fingerprint_count', COALESCE(pr.value_fingerprint_count, 0),
                'value_fingerprints_complete',
                  COALESCE(pr.value_fingerprint_count, 0) <= {_CLAIM_FINGERPRINT_PREVIEW_LIMIT},
                'has_conflict', COALESCE(pr.value_fingerprint_count, 0) > 1,
                'statuses', COALESCE(pr.statuses, '[]'::jsonb),
                'latest_recorded_at', CASE WHEN pr.latest_recorded_at IS NULL
                  THEN NULL
                  ELSE CASE WHEN pg_typeof(
                    (SELECT recorded_at FROM all_sources LIMIT 0)
                  ) = 'timestamp with time zone'::regtype
                    THEN public.lodge_profile_timestamptz_text(pr.latest_recorded_at::timestamptz)
                    ELSE public.lodge_profile_timestamp_text(pr.latest_recorded_at::timestamp) END
                END,
                'confidence', pr.confidence
              ) value
            FROM selected_claim_names n JOIN selected s ON s.id = n.id
            LEFT JOIN effective_props ep ON ep.id = n.id
            LEFT JOIN property_claim_rollups pr
              ON pr.entity_id = n.id AND pr.property_name = n.property_name
        ), claim_lists AS (
            SELECT id, jsonb_agg(value ORDER BY property_name COLLATE "C") value,
                   max(total_count) total_count
            FROM claims GROUP BY id
        ), {PROFILE_DIGEST_CTES}, generated AS (
            SELECT s.id, s.tenant_id, s.project_id, s.project_branch_id, s.canonical_name,
              props.value properties, ep.value profile_properties,
              CASE WHEN btrim(COALESCE(s.context_summary, '')) <> ''
                THEN left(btrim(s.context_summary), 4000)
                ELSE replace(s.entity_type, '_', ' ') || ' entity' ||
                  CASE WHEN (sc.value->>'tabular_contributions')::int +
                    (sc.value->>'document_contributions')::int +
                    (sc.value->>'source_contributions')::int > 0
                    THEN '. ' || ((sc.value->>'tabular_contributions')::int +
                      (sc.value->>'document_contributions')::int +
                      (sc.value->>'source_contributions')::int) || ' source contributions' ELSE '' END ||
                  CASE WHEN (SELECT count(*) FROM jsonb_object_keys(props.value)) > 0 THEN '. properties: ' ||
                    (SELECT string_agg(key, ', ' ORDER BY key COLLATE "C") FROM
                      (SELECT key FROM jsonb_object_keys(props.value) key
                        ORDER BY key COLLATE "C" LIMIT 6) keys) ELSE '' END
              END summary,
              sc.value source_counts, COALESCE(ps.value, '{{}}'::jsonb) property_summaries,
              COALESCE(cl.value, '[]'::jsonb) claim_groups,
              COALESCE(pt.total_count, 0) property_total_count,
              COALESCE(cl.total_count, 0) claim_group_total_count,
              sc.last_source_at, sc.projection_run_id, ds.entity_state, ds.property_state,
              ds.tabular_state, ds.document_state, ds.source_state
            FROM selected s JOIN props ON props.id = s.id
            JOIN effective_props ep ON ep.id = s.id
            LEFT JOIN property_totals pt ON pt.id = s.id
            JOIN source_counts sc ON sc.id = s.id
            LEFT JOIN property_summaries ps ON ps.entity_id = s.id
            LEFT JOIN claim_lists cl ON cl.id = s.id
            JOIN digest_states ds ON ds.id = s.id
        ), values_to_write AS (
            -- A profile that does not exist yet starts from the ledger of edits.
            SELECT g.*, COALESCE(before.user_overrides,
                lodge_ledger_user_overrides(g.id, g.project_branch_id)) overrides,
              COALESCE(before.action_writeback,
                lodge_ledger_action_writeback(g.id, g.project_branch_id)) action_writeback,
              COALESCE(before.user_override_fields, '[]'::jsonb) user_override_fields,
              before.last_user_edit_at,
              encode(digest(convert_to('profile-source-v3', 'UTF8') ||
                g.entity_state || g.property_state || g.tabular_state ||
                g.document_state || g.source_state, 'sha256'), 'hex') source_fingerprint
            FROM generated g
            LEFT JOIN before_states before ON before.entity_id = g.id
        ), written AS (
          INSERT INTO entity_profiles (
            id, created_at, updated_at, tenant_id, project_id, project_branch_id, entity_id,
            display_name, summary, profile_properties, claim_groups, conflicts,
            provenance_summary, source_counts, generated_fields, user_overrides,
            action_writeback, user_override_fields, freshness_status, source_fingerprint,
            materialized_at, last_source_at, last_user_edit_at, projection_run_id
          )
          SELECT gen_random_uuid(), CURRENT_TIMESTAMP, CURRENT_TIMESTAMP, v.tenant_id,
            v.project_id, v.project_branch_id, v.id,
            COALESCE(NULLIF(v.overrides->>'display_name', ''), v.canonical_name),
            CASE WHEN v.overrides ? 'summary' THEN COALESCE(v.overrides->>'summary', '')
              ELSE v.summary END,
            v.profile_properties,
            v.claim_groups,
            COALESCE((SELECT jsonb_agg(group_row ORDER BY (group_row->>'property_name') COLLATE "C")
              FROM jsonb_array_elements(v.claim_groups) group_row
              WHERE (group_row->>'has_conflict')::boolean), '[]'::jsonb),
            jsonb_build_object('property_count',
              (SELECT count(*) FROM jsonb_object_keys(v.profile_properties)),
              'claim_group_count', jsonb_array_length(v.claim_groups),
              'property_summaries', v.property_summaries,
              'property_total_count', v.property_total_count,
              'properties_complete', v.property_total_count <= {_PROFILE_PROPERTY_LIMIT},
              'claim_group_total_count', v.claim_group_total_count,
              'claim_groups_complete', v.claim_group_total_count <= {_CLAIM_GROUP_LIMIT},
              'conflict_count', (SELECT count(*) FROM jsonb_array_elements(v.claim_groups) row
                WHERE (row->>'has_conflict')::boolean),
              'evidence_count', (SELECT COALESCE(sum((row->>'evidence_count')::int), 0)
                FROM jsonb_array_elements(v.claim_groups) row)),
            v.source_counts,
            jsonb_build_object('display_name', v.canonical_name, 'summary', v.summary,
              'properties', v.properties),
            v.overrides, v.action_writeback, v.user_override_fields, 'fresh', v.source_fingerprint,
            CURRENT_TIMESTAMP, v.last_source_at,
            CASE WHEN v.overrides ? 'updated_at' THEN (v.overrides->>'updated_at')::timestamptz
              ELSE v.last_user_edit_at END, v.projection_run_id
          FROM values_to_write v
          ON CONFLICT ON CONSTRAINT uq_entity_profiles_entity DO UPDATE SET
            updated_at = EXCLUDED.updated_at, display_name = EXCLUDED.display_name,
            summary = EXCLUDED.summary, profile_properties = EXCLUDED.profile_properties,
            claim_groups = EXCLUDED.claim_groups, conflicts = EXCLUDED.conflicts,
            provenance_summary = EXCLUDED.provenance_summary, source_counts = EXCLUDED.source_counts,
            generated_fields = EXCLUDED.generated_fields, user_overrides = EXCLUDED.user_overrides,
            freshness_status = 'fresh', source_fingerprint = EXCLUDED.source_fingerprint,
            materialized_at = EXCLUDED.materialized_at, last_source_at = EXCLUDED.last_source_at,
            projection_run_id = EXCLUDED.projection_run_id, action_writeback = EXCLUDED.action_writeback,
            user_override_fields = EXCLUDED.user_override_fields, last_user_edit_at = EXCLUDED.last_user_edit_at
          WHERE EXISTS (
            SELECT 1 FROM profile_existing expected
            WHERE expected.entity_id = entity_profiles.entity_id
              AND expected.row_version = entity_profiles.xmin::text
          ) AND (entity_profiles.source_fingerprint IS DISTINCT FROM EXCLUDED.source_fingerprint
             OR entity_profiles.freshness_status IS DISTINCT FROM 'fresh')
          RETURNING entity_id
        )
        SELECT
          (SELECT count(*) FROM requested r LEFT JOIN selected s ON s.id = r.id
            WHERE s.id IS NULL) missing,
          (SELECT count(*) FROM selected s LEFT JOIN before_states b ON b.entity_id = s.id
            WHERE b.entity_id IS NULL) materialized,
          (SELECT count(*) FROM written w JOIN before_states b ON b.entity_id = w.entity_id) refreshed,
          (SELECT count(*) FROM selected s JOIN before_states b ON b.entity_id = s.id
            LEFT JOIN written w ON w.entity_id = s.id WHERE w.entity_id IS NULL) reused,
          (SELECT array_agg(entity_id) FROM written) written_ids
        """
    )
    stage_started = stage_timer()
    try:
        counts = execute_profile_statement(session, statement, params)
    finally:
        if stage_recorder is not None:
            stage_recorder("entity_profiles.native_sql", stage_started, len(requested_ids))
    return EntityProfileMaterializationSummary(
        profiles_materialized=int(counts.materialized or 0),
        profiles_refreshed=int(counts.refreshed or 0),
        profiles_reused=int(counts.reused or 0),
        missing_entities=int(counts.missing or 0),
    )


__all__ = ["materialize_profiles_set_based"]
