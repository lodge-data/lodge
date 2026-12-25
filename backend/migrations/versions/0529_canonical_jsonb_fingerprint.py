"""Add the canonical JSON serializer used by native provenance writes.

Revision ID: 0529
Revises: 0528
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

from backend.migrations.concurrent_indexes import (
    drop_index_concurrently,
    ensure_index_concurrently,
)

revision = "0529"
down_revision = "0528"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Duplicate evidence is retained before the live natural-key index is
    # introduced.  The archive is intentionally append-only and is not
    # dropped by downgrade: it is the retrieval path for the exact row that
    # was removed, including timestamps and all evidence columns.
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS ontology_property_provenance_dedup_archive (
          archive_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          original_provenance_id uuid NOT NULL,
          survivor_provenance_id uuid NOT NULL,
          migration_revision varchar(32) NOT NULL,
          reason varchar(128) NOT NULL,
          archived_at timestamptz NOT NULL DEFAULT now(),
          archived_row jsonb NOT NULL,
          CONSTRAINT ck_ontology_property_prov_archive_distinct_rows
            CHECK (original_provenance_id <> survivor_provenance_id),
          CONSTRAINT uq_ontology_property_prov_archive_row
            UNIQUE (migration_revision, original_provenance_id)
        )
        """
    )
    op.execute(
        """
        CREATE INDEX IF NOT EXISTS
          ix_ontology_property_prov_archive_survivor
        ON ontology_property_provenance_dedup_archive (survivor_provenance_id)
        """
    )
    conflicting_duplicates = (
        op.get_bind()
        .execute(
            sa.text(
                """
            SELECT count(*) FROM (
              SELECT entity_tabular_contribution_id, property_name, target_kind
              FROM ontology_property_provenance AS p
              WHERE entity_tabular_contribution_id IS NOT NULL
                AND target_kind = 'entity_property'
              GROUP BY entity_tabular_contribution_id, property_name, target_kind
              HAVING count(DISTINCT (
                to_jsonb(p) - ARRAY['id', 'created_at', 'updated_at']
              )) > 1
            ) conflicts
            """
            )
        )
        .scalar_one()
    )
    if conflicting_duplicates:
        raise RuntimeError(
            "tabular property provenance duplicates have conflicting evidence; "
            "refusing destructive dedupe"
        )
    duplicate_rows = (
        op.get_bind()
        .execute(
            sa.text(
                """
            SELECT COALESCE(sum(row_count - 1), 0) FROM (
              SELECT count(*) AS row_count
              FROM ontology_property_provenance
              WHERE entity_tabular_contribution_id IS NOT NULL
                AND target_kind = 'entity_property'
              GROUP BY entity_tabular_contribution_id, property_name, target_kind
              HAVING count(*) > 1
            ) duplicates
            """
            )
        )
        .scalar_one()
    )
    op.execute(
        r"""
        CREATE OR REPLACE FUNCTION lodge_json_string(value text) RETURNS text
        LANGUAGE plpgsql IMMUTABLE STRICT AS $function$
        DECLARE
          result text;
        BEGIN
          SELECT '"' || COALESCE(string_agg(piece, '' ORDER BY index), '') || '"'
            INTO result
            FROM (
              SELECT index, ascii(substr(value, index, 1)) AS codepoint,
                substr(value, index, 1) AS character
              FROM generate_series(1, char_length(value)) AS positions(index)
            ) chars
            CROSS JOIN LATERAL (
              SELECT CASE
                WHEN character = '"' THEN E'\\\"'
                WHEN character = E'\\' THEN E'\\\\'
                WHEN codepoint = 8 THEN E'\\b'
                WHEN codepoint = 9 THEN E'\\t'
                WHEN codepoint = 10 THEN E'\\n'
                WHEN codepoint = 12 THEN E'\\f'
                WHEN codepoint = 13 THEN E'\\r'
                WHEN codepoint < 32 THEN E'\\u' || lpad(to_hex(codepoint), 4, '0')
                WHEN codepoint <= 127 THEN character
                WHEN codepoint <= 65535 THEN E'\\u' || lpad(to_hex(codepoint), 4, '0')
                ELSE E'\\u' || lpad(to_hex(((codepoint - 65536) >> 10) + 55296), 4, '0')
                  || E'\\u' || lpad(to_hex(((codepoint - 65536) & 1023) + 56320), 4, '0')
              END AS piece
            ) encoded;
          RETURN result;
        END;
        $function$;

        CREATE OR REPLACE FUNCTION lodge_python_float_text(raw text) RETURNS text
        LANGUAGE plpgsql IMMUTABLE STRICT AS $function$
        DECLARE
          rendered text := lower((raw::double precision)::text);
          pieces text[];
          mantissa text;
          exponent integer;
          sign text := '';
          digits text;
          decimal_at integer;
        BEGIN
          IF rendered !~ '[e]' THEN
            IF rendered !~ '[.]' THEN rendered := rendered || '.0'; END IF;
            RETURN rendered;
          END IF;
          pieces := regexp_split_to_array(rendered, 'e');
          mantissa := pieces[1];
          exponent := pieces[2]::integer;
          IF left(mantissa, 1) = '-' THEN
            sign := '-';
            mantissa := substr(mantissa, 2);
          END IF;
          IF exponent >= -4 AND exponent < 16 THEN
            decimal_at := COALESCE(NULLIF(strpos(mantissa, '.'), 0), char_length(mantissa) + 1)
              - 1 + exponent;
            digits := replace(mantissa, '.', '');
            IF decimal_at <= 0 THEN
              RETURN sign || '0.' || repeat('0', -decimal_at) || digits;
            ELSIF decimal_at >= char_length(digits) THEN
              RETURN sign || digits || repeat('0', decimal_at - char_length(digits)) || '.0';
            END IF;
            RETURN sign || substr(digits, 1, decimal_at) || '.'
              || substr(digits, decimal_at + 1);
          END IF;
          RETURN sign || mantissa || 'e' || CASE WHEN exponent >= 0 THEN '+' ELSE '-' END
            || lpad(abs(exponent)::text, 2, '0');
        END;
        $function$;

        CREATE OR REPLACE FUNCTION lodge_canonical_json_text(value json) RETURNS text
        LANGUAGE plpgsql IMMUTABLE STRICT AS $function$
        DECLARE
          kind text := json_typeof(value);
          result text;
          raw text;
        BEGIN
          IF kind IN ('null', 'boolean') THEN RETURN value::text; END IF;
          IF kind = 'number' THEN
            raw := value::text;
            IF raw ~ '[.]|[eE]' THEN
              RETURN lodge_python_float_text(raw);
            END IF;
            RETURN raw;
          END IF;
          IF kind = 'string' THEN
            RETURN lodge_json_string(value #>> '{}');
          END IF;
          IF kind = 'array' THEN
            SELECT '[' || COALESCE(string_agg(lodge_canonical_json_text(item), ','
              ORDER BY ordinality), '') || ']'
              INTO result
              FROM json_array_elements(value) WITH ORDINALITY AS items(item, ordinality);
            RETURN result;
          END IF;
          SELECT '{' || COALESCE(string_agg(
            lodge_json_string(key) || ':' || lodge_canonical_json_text(item),
            ',' ORDER BY key COLLATE "C"), '') || '}'
            INTO result
            FROM json_each(value) AS entries(key, item);
          RETURN result;
        END;
        $function$;

        CREATE OR REPLACE FUNCTION lodge_canonical_jsonb_text(value jsonb) RETURNS text
        LANGUAGE sql IMMUTABLE STRICT AS $function$
          SELECT lodge_canonical_json_text(value::json)
        $function$;

        """
    )
    op.execute(
        """
        WITH ranked AS (
          SELECT p.*,
            row_number() OVER (
              PARTITION BY p.entity_tabular_contribution_id, p.property_name, p.target_kind
              ORDER BY p.created_at, p.id
            ) AS ordinal,
            first_value(p.id) OVER (
              PARTITION BY p.entity_tabular_contribution_id, p.property_name, p.target_kind
              ORDER BY p.created_at, p.id
            ) AS survivor_id
          FROM ontology_property_provenance AS p
          WHERE p.entity_tabular_contribution_id IS NOT NULL
            AND p.target_kind = 'entity_property'
        )
        INSERT INTO ontology_property_provenance_dedup_archive (
          original_provenance_id, survivor_provenance_id, migration_revision,
          reason, archived_row
        )
        SELECT id, survivor_id, '0529',
          'duplicate tabular entity-property provenance',
          to_jsonb(ranked) - 'ordinal' - 'survivor_id'
        FROM ranked
        WHERE ordinal > 1
        ON CONFLICT (migration_revision, original_provenance_id) DO NOTHING
        """
    )
    archived_rows = (
        op.get_bind()
        .execute(
            sa.text(
                """
            SELECT count(*)
            FROM ontology_property_provenance_dedup_archive
            WHERE migration_revision = '0529'
              AND reason = 'duplicate tabular entity-property provenance'
            """
            )
        )
        .scalar_one()
    )
    archived_integrity = (
        op.get_bind()
        .execute(
            sa.text(
                """
            SELECT count(*)
            FROM ontology_property_provenance_dedup_archive
            WHERE migration_revision = '0529'
              AND reason = 'duplicate tabular entity-property provenance'
              AND (archived_row->>'id')::uuid = original_provenance_id
              AND original_provenance_id <> survivor_provenance_id
            """
            )
        )
        .scalar_one()
    )
    if archived_rows < duplicate_rows or archived_integrity < duplicate_rows:
        raise RuntimeError(
            "tabular property provenance dedupe archive is incomplete: "
            f"expected {duplicate_rows}, archived {archived_rows}, "
            f"integrity-checked {archived_integrity}"
        )
    # READ COMMITTED can see new or changed rows after archival. Only remove
    # an exact archived version that is still a duplicate; any remaining
    # duplicates abort below instead of deleting unarchived evidence.
    op.execute(
        """
        WITH ranked AS (
          SELECT id, row_number() OVER (
            PARTITION BY entity_tabular_contribution_id, property_name, target_kind
            ORDER BY created_at, id
          ) AS ordinal
          FROM ontology_property_provenance
          WHERE entity_tabular_contribution_id IS NOT NULL
            AND target_kind = 'entity_property'
        )
        DELETE FROM ontology_property_provenance AS p
        USING ranked AS duplicate, ontology_property_provenance_dedup_archive AS archived
        WHERE archived.migration_revision = '0529'
          AND archived.reason = 'duplicate tabular entity-property provenance'
          AND p.id = duplicate.id AND duplicate.ordinal > 1
          AND p.id = archived.original_provenance_id
          AND to_jsonb(p) = archived.archived_row
        """
    )
    duplicate_count = (
        op.get_bind()
        .execute(
            sa.text(
                """
            SELECT count(*) FROM (
              SELECT entity_tabular_contribution_id, property_name, target_kind
              FROM ontology_property_provenance
              WHERE entity_tabular_contribution_id IS NOT NULL
                AND target_kind = 'entity_property'
              GROUP BY entity_tabular_contribution_id, property_name, target_kind
              HAVING count(*) > 1
            ) duplicates
            """
            )
        )
        .scalar_one()
    )
    if duplicate_count:
        raise RuntimeError("tabular property provenance duplicate cleanup did not converge")
    existing_index = (
        op.get_bind()
        .execute(
            sa.text(
                """
            SELECT indexrelid::regclass::text,
              indisunique AND indisvalid AND indisready
                AND indrelid = 'ontology_property_provenance'::regclass
                AND (
                  SELECT array_agg(columns.attname::text ORDER BY positions.ordinality)
                  FROM unnest(indkey) WITH ORDINALITY AS positions(attnum, ordinality)
                  JOIN pg_attribute AS columns
                    ON columns.attrelid = indrelid
                   AND columns.attnum = positions.attnum
                ) = ARRAY[
                  'entity_tabular_contribution_id', 'property_name', 'target_kind'
                ]
                AND regexp_replace(pg_get_expr(indpred, indrelid), '[[:space:]]+', '', 'g') =
                  $$((entity_tabular_contribution_idISNOTNULL)AND((target_kind)::text='entity_property'::text))$$
              AS exact_definition
            FROM pg_index
            WHERE indexrelid::regclass::text =
              'uq_ontology_property_prov_tabular_entity_property'
            """
            )
        )
        .first()
    )
    if existing_index and not existing_index.exact_definition:
        drop_index_concurrently(op, "uq_ontology_property_prov_tabular_entity_property")
    if not existing_index or not existing_index.exact_definition:
        ensure_index_concurrently(
            op,
            index_name="uq_ontology_property_prov_tabular_entity_property",
            table_name="ontology_property_provenance",
            columns=["entity_tabular_contribution_id", "property_name", "target_kind"],
            unique=True,
            where=sa.text(
                "entity_tabular_contribution_id IS NOT NULL AND target_kind = 'entity_property'"
            ),
            expected_fragments=(
                "create unique index",
                "(entity_tabular_contribution_id, property_name, target_kind)",
                "entity_tabular_contribution_id is not null",
                "'entity_property'",
            ),
        )
    index_ready = (
        op.get_bind()
        .execute(
            sa.text(
                """
            SELECT indisvalid AND indisready
            FROM pg_index
            WHERE indexrelid::regclass::text =
              'uq_ontology_property_prov_tabular_entity_property'
            """
            )
        )
        .scalar_one_or_none()
    )
    if index_ready is not True:
        raise RuntimeError("tabular property provenance unique index is not valid and ready")


def downgrade() -> None:
    drop_index_concurrently(op, "uq_ontology_property_prov_tabular_entity_property")
    op.execute("DROP FUNCTION IF EXISTS lodge_canonical_jsonb_text(jsonb)")
    op.execute("DROP FUNCTION IF EXISTS lodge_canonical_json_text(json)")
    op.execute("DROP FUNCTION IF EXISTS lodge_python_float_text(text)")
    op.execute("DROP FUNCTION IF EXISTS lodge_json_string(text)")
