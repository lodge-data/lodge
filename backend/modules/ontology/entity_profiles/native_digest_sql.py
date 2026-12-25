"""SQL fragment for fixed-state native profile source digests."""

PROFILE_DIGEST_CTES = r"""
digest_items AS (
    SELECT s.id entity_id, 0 section,
      public.lodge_canonical_jsonb_text(jsonb_build_object(
        'id', s.id::text,
        'profile_summary_generator', 'deterministic_profile_summary_v1',
        'updated_at', CASE WHEN pg_typeof(s.updated_at) = 'timestamp with time zone'::regtype
          THEN public.lodge_profile_timestamptz_text(s.updated_at::timestamptz)
          ELSE public.lodge_profile_timestamp_text(s.updated_at::timestamp) END,
        'canonical_name', s.canonical_name,
        'aliases', COALESCE((SELECT jsonb_agg(to_jsonb(alias) ORDER BY alias COLLATE "C")
          FROM unnest(s.aliases) alias), '[]'::jsonb),
        'properties', CASE WHEN jsonb_typeof(s.properties::jsonb) = 'object'
          THEN COALESCE((SELECT jsonb_object_agg(kept.key, kept.value)
            FROM jsonb_each(s.properties::jsonb) kept
            WHERE left(kept.key, 8) <> '__lodge_'), '{}'::jsonb)
          ELSE '{}'::jsonb END,
        'mention_count', s.mention_count,
        'source_documents', COALESCE((SELECT jsonb_agg(to_jsonb(doc)
          ORDER BY doc::text COLLATE "C") FROM unnest(s.source_documents) doc), '[]'::jsonb),
        'context_summary', COALESCE(s.context_summary, ''),
        'archived_at', CASE WHEN pg_typeof(s.archived_at) = 'timestamp with time zone'::regtype
          THEN public.lodge_profile_timestamptz_text(s.archived_at::timestamptz)
          ELSE public.lodge_profile_timestamp_text(s.archived_at::timestamp) END
      )) item
    FROM selected s
    UNION ALL
    SELECT p.entity_id, 1,
      '{"id":' || public.lodge_profile_json_string(p.id::text) ||
        ',"projection_run_id":' ||
          COALESCE(public.lodge_profile_json_string(p.projection_run_id::text), 'null') ||
        ',"property_name":' ||
          COALESCE(public.lodge_profile_json_string(p.property_name), 'null') ||
        ',"source_id":' || public.lodge_profile_json_string(COALESCE(p.source_id::text, 'None')) ||
        ',"source_kind":' || COALESCE(public.lodge_profile_json_string(p.source_kind), 'null') ||
        ',"status":' || COALESCE(public.lodge_profile_json_string(p.status), 'null') ||
        ',"updated_at":' || COALESCE(public.lodge_profile_json_string(CASE
          WHEN pg_typeof((SELECT recorded_at FROM all_sources LIMIT 0)) =
            'timestamp with time zone'::regtype
          THEN public.lodge_profile_timestamptz_text(p.updated_at::timestamptz)
          ELSE public.lodge_profile_timestamp_text(p.updated_at::timestamp) END), 'null') ||
        ',"value_fingerprint":' ||
          COALESCE(public.lodge_profile_json_string(p.value_fingerprint), 'null') || '}'
    FROM scoped_property_rows p
    UNION ALL
    SELECT c.entity_id, 2,
      public.lodge_canonical_jsonb_text(jsonb_build_object(
        'id', c.id::text, 'mapping_id', c.mapping_id::text, 'row_key', c.row_key,
        'updated_at', CASE WHEN pg_typeof(
          (SELECT recorded_at FROM all_sources LIMIT 0)
        ) = 'timestamp with time zone'::regtype
          THEN public.lodge_profile_timestamptz_text(c.updated_at::timestamptz)
          ELSE public.lodge_profile_timestamp_text(c.updated_at::timestamp) END))
    FROM scoped_tabular_rows c
    UNION ALL
    SELECT d.entity_id, 3,
      public.lodge_canonical_jsonb_text(jsonb_build_object(
        'id', d.id::text, 'document_id', d.document_id::text, 'mention_count', d.mention_count,
        'updated_at', CASE WHEN pg_typeof(
          (SELECT recorded_at FROM all_sources LIMIT 0)
        ) = 'timestamp with time zone'::regtype
          THEN public.lodge_profile_timestamptz_text(d.updated_at::timestamptz)
          ELSE public.lodge_profile_timestamp_text(d.updated_at::timestamp) END))
    FROM scoped_document_rows d
    UNION ALL
    SELECT o.canonical_entity_id, 4,
      public.lodge_canonical_jsonb_text(jsonb_build_object(
        'id', o.id::text, 'source_asset_kind', o.source_asset_kind,
        'source_asset_id', o.source_asset_id::text, 'contribution_key', o.contribution_key,
        'status', o.status,
        'updated_at', CASE WHEN pg_typeof(
          (SELECT recorded_at FROM all_sources LIMIT 0)
        ) = 'timestamp with time zone'::regtype
          THEN public.lodge_profile_timestamptz_text(o.updated_at::timestamptz)
          ELSE public.lodge_profile_timestamp_text(o.updated_at::timestamp) END))
    FROM scoped_source_rows o
), section_digests AS (
    SELECT entity_id, section,
      digest(convert_to(
        'profile-source-v3:section:' || count(*)::text || ':a:' ||
        bit_xor(('x' || encode(substring(item_hash.hash FROM 1 FOR 32), 'hex'))::bit(256))::text ||
        ':b:' || bit_xor(
          ('x' || encode(substring(item_hash.hash FROM 33 FOR 32), 'hex'))::bit(256)
        )::text,
        'UTF8'), 'sha256') state
    FROM digest_items
    CROSS JOIN LATERAL (
      SELECT digest(convert_to('profile-source-v3:item:' || item, 'UTF8'), 'sha512') hash
    ) item_hash
    GROUP BY entity_id, section
), empty_section AS (
    SELECT digest(convert_to(
      'profile-source-v3:section:0:a:' || repeat('0', 256) || ':b:' || repeat('0', 256),
      'UTF8'), 'sha256') state
), digest_states AS (
    SELECT s.id,
      COALESCE(e.state, empty_section.state) entity_state,
      COALESCE(p.state, empty_section.state) property_state,
      COALESCE(t.state, empty_section.state) tabular_state,
      COALESCE(d.state, empty_section.state) document_state,
      COALESCE(o.state, empty_section.state) source_state
    FROM selected s CROSS JOIN empty_section
    LEFT JOIN section_digests e ON e.entity_id = s.id AND e.section = 0
    LEFT JOIN section_digests p ON p.entity_id = s.id AND p.section = 1
    LEFT JOIN section_digests t ON t.entity_id = s.id AND t.section = 2
    LEFT JOIN section_digests d ON d.entity_id = s.id AND d.section = 3
    LEFT JOIN section_digests o ON o.entity_id = s.id AND o.section = 4
)
"""

__all__ = ["PROFILE_DIGEST_CTES"]
