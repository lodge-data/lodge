"""Unit tests for asset-level restore from backup.

Tests the COPY block parser and column-value coercion logic without
spinning up Postgres or real backup files.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from backend.core.ops.backup import (
    _PG_NULL,
    AssetExtractResult,
    _coerce_column_value,
    _parse_copy_block,
)


class TestParseCopyBlock:
    _SAMPLE_OUTPUT = """
SET statement_timeout = 0;
SET lock_timeout = 0;

COPY public.documents (id, tenant_id, title, created_at) FROM stdin;
550e8400-e29b-41d4-a716-446655440000\t\\N\tTest doc\t2026-01-01 12:00:00+00
aaaabbbb-cccc-dddd-eeee-000000000001\t\\N\tOther doc\t2026-01-02 12:00:00+00
\\.
""".strip()

    def test_parses_column_names(self) -> None:
        columns, _ = _parse_copy_block(self._SAMPLE_OUTPUT)
        assert columns == ["id", "tenant_id", "title", "created_at"]

    def test_parses_row_count(self) -> None:
        _, rows = _parse_copy_block(self._SAMPLE_OUTPUT)
        assert len(rows) == 2

    def test_parses_row_values(self) -> None:
        _, rows = _parse_copy_block(self._SAMPLE_OUTPUT)
        assert rows[0][0] == "550e8400-e29b-41d4-a716-446655440000"
        assert rows[0][1] == _PG_NULL
        assert rows[0][2] == "Test doc"

    def test_returns_empty_when_no_copy_block(self) -> None:
        columns, rows = _parse_copy_block("SET statement_timeout = 0;\n")
        assert columns == []
        assert rows == []

    def test_handles_case_insensitive_copy_header(self) -> None:
        output = "copy public.foo (id, name) FROM STDIN;\nabc\tdef\n\\.\n"
        columns, rows = _parse_copy_block(output)
        assert columns == ["id", "name"]
        assert rows == [["abc", "def"]]

    def test_handles_quoted_column_names(self) -> None:
        output = 'COPY public.foo ("id", "tenant_id") FROM stdin;\nval1\tval2\n\\.\n'
        columns, _ = _parse_copy_block(output)
        assert columns == ["id", "tenant_id"]

    def test_stops_at_end_marker(self) -> None:
        output = "COPY x (id) FROM stdin;\naaa\n\\.\nbbb\n"
        _, rows = _parse_copy_block(output)
        # 'bbb' appears after the end marker and must not be included.
        assert rows == [["aaa"]]


class TestCoerceColumnValue:
    """Coerce raw COPY strings to Python types.

    We use column objects from a real SQLAlchemy model (Document) to
    exercise the actual type mapping. This avoids constructing mock Column
    objects by hand.
    """

    def _doc_col(self, col_name: str):
        from backend.models.documents.documents import Document

        return Document.__table__.c[col_name]

    def test_coerce_uuid(self) -> None:
        uid = "550e8400-e29b-41d4-a716-446655440000"
        col = self._doc_col("id")
        result = _coerce_column_value(col, uid)
        assert isinstance(result, uuid.UUID)
        assert str(result) == uid

    def test_coerce_string_stays_string(self) -> None:
        col = self._doc_col("title")
        result = _coerce_column_value(col, "My document")
        assert result == "My document"

    def test_coerce_boolean_t(self) -> None:
        from backend.models.access.users import User

        col = User.__table__.c["is_active"]
        assert _coerce_column_value(col, "t") is True

    def test_coerce_boolean_false(self) -> None:
        from backend.models.access.users import User

        col = User.__table__.c["is_active"]
        assert _coerce_column_value(col, "f") is False

    def test_coerce_integer(self) -> None:
        from backend.models.assets.versions import AssetVersion

        col = AssetVersion.__table__.c["version_number"]
        result = _coerce_column_value(col, "42")
        assert result == 42
        assert isinstance(result, int)

    def test_coerce_datetime(self) -> None:
        col = self._doc_col("created_at")
        raw = "2026-01-15 10:30:00+00"
        result = _coerce_column_value(col, raw)
        assert isinstance(result, datetime)


class TestAssetExtractResult:
    def test_not_found_result(self) -> None:
        aid = uuid.uuid4()
        r = AssetExtractResult(found=False, table_name="documents", asset_id=aid, row_data=None)
        assert not r.found
        assert r.row_data is None

    def test_found_result(self) -> None:
        aid = uuid.uuid4()
        r = AssetExtractResult(
            found=True,
            table_name="documents",
            asset_id=aid,
            row_data={"id": aid, "title": "hello"},
        )
        assert r.found
        assert r.row_data is not None
        assert r.row_data["title"] == "hello"
