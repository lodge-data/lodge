"""``lodge_json_string`` escapes in one pass instead of one ``substr`` per character.

Revision ID: 0574
Revises: 0573
Create Date: 2026-09-19 10:20:00.000000

The provenance fingerprint canonicalises every property value in SQL so it
matches the Python side byte for byte. The string case walked the text
with ``substr(value, index, 1)`` for every index: on a multibyte text each
call scans from the start, so a 200 KB advisory summary cost minutes and
the whole materialization died on its statement timeout. The output is
unchanged; the walk is now a single split with ordinality, and printable
ASCII without quotes or backslashes skips the walk altogether.
"""

from __future__ import annotations

from alembic import op

revision = "0574"
down_revision = "0573"
branch_labels = None
depends_on = None

LODGE_JSON_STRING_SQL = r"""
CREATE OR REPLACE FUNCTION lodge_json_string(value text) RETURNS text
LANGUAGE plpgsql IMMUTABLE STRICT AS $function$
DECLARE
  result text;
BEGIN
  -- Printable ASCII with no quote or backslash is its own escaping.
  IF octet_length(value) = char_length(value)
     AND position('"' IN value) = 0
     AND position('\' IN value) = 0
     AND value ~ '^[[:print:]]*$' THEN
    RETURN '"' || value || '"';
  END IF;
  SELECT '"' || COALESCE(string_agg(piece, '' ORDER BY index), '') || '"'
    INTO result
    FROM regexp_split_to_table(value, '') WITH ORDINALITY AS chars(character, index)
    CROSS JOIN LATERAL (SELECT ascii(character) AS codepoint) codepoints
    CROSS JOIN LATERAL (
      SELECT CASE
        WHEN character = '"' THEN E'\\"'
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
"""

PREVIOUS_LODGE_JSON_STRING_SQL = r"""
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
        WHEN character = '"' THEN E'\\"'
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
"""


def upgrade() -> None:
    op.execute(LODGE_JSON_STRING_SQL)


def downgrade() -> None:
    op.execute(PREVIOUS_LODGE_JSON_STRING_SQL)
