from __future__ import annotations

import pytest

from backend.core.agent.sql_text import (
    rewrite_project_table_aliases,
    strip_trailing_statement_semicolons,
)

pytestmark = pytest.mark.unit


def test_strip_trailing_statement_semicolons_removes_common_sql_terminator() -> None:
    assert (
        strip_trailing_statement_semicolons(" SELECT * FROM data_a1b2c3d4_contacts LIMIT 1;  ")
        == "SELECT * FROM data_a1b2c3d4_contacts LIMIT 1"
    )


def test_strip_trailing_statement_semicolons_preserves_internal_semicolons() -> None:
    assert (
        strip_trailing_statement_semicolons("SELECT ';' AS literal FROM data_a1b2c3d4_contacts;")
        == "SELECT ';' AS literal FROM data_a1b2c3d4_contacts"
    )


def test_rewrite_project_table_aliases_accepts_display_names() -> None:
    sql = 'SELECT * FROM "Combined Contacts and Firecrawl" LIMIT 10'

    assert (
        rewrite_project_table_aliases(
            sql,
            [
                {
                    "display_name": "Combined Contacts and Firecrawl",
                    "pg_table_name": "data_2707a147_combined_contacts_and_firecrawl",
                }
            ],
        )
        == 'SELECT * FROM "data_2707a147_combined_contacts_and_firecrawl" LIMIT 10'
    )


def test_rewrite_project_table_aliases_accepts_slugged_visible_names() -> None:
    sql = "SELECT * FROM combined_contacts_and_firecrawl WHERE organization IS NOT NULL"

    assert rewrite_project_table_aliases(
        sql,
        [
            {
                "display_name": "Combined Contacts and Firecrawl",
                "pg_table_name": "data_2707a147_combined_contacts_and_firecrawl",
            }
        ],
    ) == (
        "SELECT * FROM data_2707a147_combined_contacts_and_firecrawl WHERE organization IS NOT NULL"
    )


def test_rewrite_project_table_aliases_accepts_catalog_datatable_id() -> None:
    sql = "SELECT * FROM cccccccc-0000-4000-8000-000000000020 LIMIT 1"

    assert (
        rewrite_project_table_aliases(
            sql,
            [
                {
                    "id": "cccccccc-0000-4000-8000-000000000020",
                    "display_name": "Roster sources",
                    "pg_table_name": "data_7141cd01_roster_sources",
                }
            ],
        )
        == "SELECT * FROM data_7141cd01_roster_sources LIMIT 1"
    )


def test_rewrite_project_table_aliases_does_not_touch_string_literals() -> None:
    sql = "SELECT 'combined_contacts_and_firecrawl' AS name"

    assert (
        rewrite_project_table_aliases(
            sql,
            [
                {
                    "display_name": "Combined Contacts and Firecrawl",
                    "pg_table_name": "data_2707a147_combined_contacts_and_firecrawl",
                }
            ],
        )
        == sql
    )
