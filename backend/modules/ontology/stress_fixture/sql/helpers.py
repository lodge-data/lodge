"""Constants and Postgres helper functions for generated ontology stress fixtures."""

from __future__ import annotations

from sqlalchemy import text
from sqlmodel import Session

SOURCE_ASSET_KIND = "ontology_stress_fixture"
PROJECTOR_ID = "ontology_stress_fixture:v1"
STRESS_AUTHOR = "stress_author"
STRESS_PUBLICATION = "stress_publication"
STRESS_INSTITUTION = "stress_institution"
STRESS_AUTHORSHIP_FACT = "stress_authorship_fact"
DERIVED_MENTION = "derived_stress_mention"
STRESS_DOCUMENT_INSTITUTION = "stress_document_institution"

# Pseudonym variants draw one stem per variant index, so duplicate counts above
# the stem count would repeat stems and break name disjointness; the fixture
# config validator caps duplicates at this value when pseudonym groups are set.
PSEUDONYM_NAME_STEM_COUNT = 5
_AUTHOR_PSEUDONYM_NAME_STEMS = (
    "Quill Aster",
    "Vox Brindle",
    "Lane Corvus",
    "Frost Dahlia",
    "Wilde Ember",
)


def pseudonym_name_sql(stems: tuple[str, ...], *, suffix_alphabet: str) -> str:
    """SQL fragment producing fully disjoint names per (group, variant) pair."""

    if len(stems) != PSEUDONYM_NAME_STEM_COUNT:
        raise ValueError(f"pseudonym name stems must have {PSEUDONYM_NAME_STEM_COUNT} entries")
    for stem in stems:
        if not stem.replace(" ", "").isalpha():
            raise ValueError("pseudonym name stems must contain only letters and spaces")
    if len(set(suffix_alphabet)) != 10 or not suffix_alphabet.isalpha():
        raise ValueError("suffix_alphabet must map the ten digits to distinct letters")
    array_items = ", ".join(f"'{stem}'" for stem in stems)
    return (
        f"(ARRAY[{array_items}])[((v - 1) % {len(stems)}) + 1]"
        " || ' ' ||"
        f" translate(lpad((g * 10 + v)::text, 10, '0'), '0123456789', '{suffix_alphabet}')"
    )


def install_sql_helpers(session: Session) -> None:
    session.execute(
        text(
            """
            CREATE OR REPLACE FUNCTION pg_temp._stress_orcid(index_value integer)
            RETURNS text
            LANGUAGE sql
            IMMUTABLE
            AS $$
              SELECT
                lpad(((index_value / 1000000000000) % 10000)::text, 4, '0') || '-' ||
                lpad(((index_value / 100000000) % 10000)::text, 4, '0') || '-' ||
                lpad(((index_value / 10000) % 10000)::text, 4, '0') || '-' ||
                lpad((index_value % 10000)::text, 4, '0')
            $$;

            CREATE OR REPLACE FUNCTION pg_temp._normalize_fixture_identifier(
              namespace_name text,
              raw_value text
            )
            RETURNS text
            LANGUAGE sql
            IMMUTABLE
            AS $$
              SELECT CASE
                WHEN namespace_name = 'doi'
                  THEN lower(regexp_replace(
                    trim(raw_value),
                    '^(doi:|https?://(dx\\.)?doi\\.org/)',
                    '',
                    'i'
                  ))
                WHEN namespace_name = 'ror_id'
                  THEN lower(regexp_replace(trim(raw_value), '^https?://ror\\.org/', '', 'i'))
                ELSE trim(raw_value)
              END
            $$;

            CREATE OR REPLACE FUNCTION pg_temp._stress_uuid(
              project_id uuid,
              batch_tag text,
              scope text,
              index_value bigint
            )
            RETURNS uuid
            LANGUAGE sql
            IMMUTABLE
            AS $$
              SELECT (
                substring(md5(project_id::text || ':' || batch_tag || ':' || scope), 1, 16)
                || lpad(to_hex(index_value), 16, '0')
              )::uuid
            $$;
            """
        )
    )


__all__ = [
    "SOURCE_ASSET_KIND",
    "PROJECTOR_ID",
    "STRESS_AUTHOR",
    "STRESS_PUBLICATION",
    "STRESS_INSTITUTION",
    "STRESS_AUTHORSHIP_FACT",
    "DERIVED_MENTION",
    "STRESS_DOCUMENT_INSTITUTION",
    "PSEUDONYM_NAME_STEM_COUNT",
    "pseudonym_name_sql",
    "install_sql_helpers",
]
