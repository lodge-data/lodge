"""Parser validation tests for the SQL transform executor."""

from __future__ import annotations

import pytest

from backend.core.transforms.execution.sql import TransformExecutionError, _validate_select_only

pytestmark = pytest.mark.unit


class TestValidateSelectOnly:
    def test_simple_select_accepted(self) -> None:
        cleaned = _validate_select_only("SELECT 1")
        assert cleaned == "SELECT 1"

    def test_trailing_semicolon_stripped(self) -> None:
        cleaned = _validate_select_only("SELECT 1;")
        assert cleaned.endswith("1")
        assert not cleaned.endswith(";")

    def test_cte_select_accepted(self) -> None:
        src = "WITH foo AS (SELECT 1 AS n) SELECT * FROM foo"
        assert _validate_select_only(src) == src

    def test_comments_stripped_before_validation(self) -> None:
        src = "-- comment\nSELECT 1"
        cleaned = _validate_select_only(src)
        assert "comment" not in cleaned
        assert "SELECT 1" in cleaned

    def test_empty_source_rejected(self) -> None:
        with pytest.raises(TransformExecutionError, match="empty"):
            _validate_select_only("   ")

    def test_only_semicolons_rejected(self) -> None:
        with pytest.raises(TransformExecutionError, match="empty"):
            _validate_select_only(";;;")

    def test_multi_statement_rejected(self) -> None:
        with pytest.raises(TransformExecutionError, match="exactly one"):
            _validate_select_only("SELECT 1; SELECT 2")

    @pytest.mark.parametrize(
        "src",
        [
            "INSERT INTO x VALUES (1)",
            "UPDATE x SET y = 1",
            "DELETE FROM x",
            "TRUNCATE TABLE x",
            "DROP TABLE x",
            "ALTER TABLE x ADD COLUMN y INTEGER",
            "CREATE TABLE x (y INTEGER)",
        ],
    )
    def test_non_select_rejected(self, src: str) -> None:
        with pytest.raises(TransformExecutionError):
            _validate_select_only(src)

    def test_cte_hiding_delete_rejected(self) -> None:
        """CTAS-from-DELETE-RETURNING attack - Postgres allows
        ``CREATE TABLE x AS (WITH d AS (DELETE FROM y RETURNING *)
        SELECT * FROM d)``. The top-level statement reports as
        SELECT but the DELETE inside the CTE writes. The token-
        walk catches it."""
        src = "WITH d AS (DELETE FROM upstream RETURNING *) SELECT * FROM d"
        with pytest.raises(TransformExecutionError, match="DML"):
            _validate_select_only(src)

    def test_cte_hiding_update_rejected(self) -> None:
        src = "WITH u AS (UPDATE upstream SET label = 'x' RETURNING *) SELECT * FROM u"
        with pytest.raises(TransformExecutionError, match="DML"):
            _validate_select_only(src)

    @pytest.mark.parametrize(
        "src",
        [
            "COPY (SELECT 1) TO '/tmp/probe.txt'",
            # Even though COPY is the entire statement here the
            # parser may not classify it as DML / DDL - the
            # dangerous-keyword guard catches it regardless.
        ],
    )
    def test_copy_keyword_rejected(self, src: str) -> None:
        with pytest.raises(TransformExecutionError):
            _validate_select_only(src)

    def test_grant_keyword_rejected(self) -> None:
        # GRANT inside a CTE-style SELECT is not legal SQL but
        # the keyword guard fires regardless of the surrounding
        # parse - defense-in-depth against future sqlparse
        # changes that might mis-classify.
        with pytest.raises(TransformExecutionError):
            _validate_select_only("GRANT ALL ON foo TO bar")

    @pytest.mark.parametrize(
        "src",
        [
            "SELECT set_config('lodge.tenant_id', 'x', true)",
            'SELECT "set_config"(\'search_path\', \'evil\', false)',
            "SELECT * FROM t WHERE SET_CONFIG ('lodge.principal_id', 'x', true) IS NULL",
        ],
    )
    def test_session_setting_changes_rejected(self, src: str) -> None:
        # The identity settings row-level security reads live in the
        # transaction transform SQL runs in.
        with pytest.raises(TransformExecutionError, match="session settings"):
            _validate_select_only(src)

    def test_a_column_named_like_set_config_is_allowed(self) -> None:
        assert _validate_select_only("SELECT set_config FROM t") == "SELECT set_config FROM t"

    def test_comment_hiding_drop_rejected(self) -> None:
        """If sqlparse fails to fully strip a comment, the inner
        DROP token would still be classified as DDL. With strip
        working correctly the comment vanishes - this test
        confirms the strip actually runs (a regression here
        would silently allow comment-hidden DDL to land)."""
        src = "SELECT 1 /* DROP TABLE */"
        cleaned = _validate_select_only(src)
        assert "DROP" not in cleaned.upper()
