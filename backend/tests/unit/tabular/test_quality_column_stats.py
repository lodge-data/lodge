"""Unit tests for the shared datatable column-statistics service."""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest

import backend.modules.quality.column_stats as stats_mod
from backend.models.tables.data_tables import DataTable

pytestmark = pytest.mark.unit


class _FakeSession:
    """Session stand-in for tests that exercise the transaction-
    dispatch or archive tiers. Both tiers read through the
    monkeypatched ``read_rows`` / DuckDB helper and never touch
    ``session.execute``; any such call is a regression."""

    def __init__(self, results=None):  # noqa: ARG002
        pass

    def execute(self, statement, params=None):  # noqa: ARG002
        raise AssertionError("unexpected execute() call on session")


def _datatable(*, columns: list[str], pg_table_name: str = "data_abcd1234_probe") -> DataTable:
    return DataTable(
        id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        display_name="Probe",
        pg_table_name=pg_table_name,
        columns=[{"name": name, "type": "TEXT"} for name in columns],
        row_count=0,
        source_filename="probe.csv",
    )


class TestComputeColumnStatistics:
    def test_transaction_tier_dispatches_to_duckdb_helper(self, monkeypatch) -> None:
        datatable = _datatable(columns=["score"])
        monkeypatch.setattr(
            stats_mod,
            "read_rows",
            lambda session, datatable, limit=None: SimpleNamespace(source="transaction", rows=[]),
        )
        expected = stats_mod.ColumnStatistics(
            column_name="score",
            data_source="transaction",
            row_count=4,
            non_null_count=3,
            null_count=1,
            distinct_non_null_count=3,
            duplicate_non_null_count=0,
            min_value=10,
            max_value=30,
            sample_values=[10, 15],
            duplicate_value_sample=[10],
        )
        captured: dict[str, object] = {}

        def _fake_duckdb_stats(session, datatable, column_name, *, sample_limit):  # noqa: ARG001
            captured["column_name"] = column_name
            captured["sample_limit"] = sample_limit
            return expected

        monkeypatch.setattr(stats_mod, "_duckdb_column_statistics", _fake_duckdb_stats)

        stats = stats_mod.compute_column_statistics(
            _FakeSession([]), datatable, "score", sample_limit=2
        )

        assert stats is expected
        assert stats.data_source == "transaction"
        assert captured == {"column_name": "score", "sample_limit": 2}

    def test_archive_fallback_keeps_stats_available(self, monkeypatch) -> None:
        datatable = _datatable(columns=["status"])

        def _fake_read_rows(session, datatable, limit=None):  # noqa: ARG001
            if limit == 1:
                return SimpleNamespace(source="archive", rows=[{"status": "draft"}])
            return SimpleNamespace(
                source="archive",
                rows=[
                    {"status": "draft"},
                    {"status": "draft"},
                    {"status": "published"},
                    {"status": None},
                ],
            )

        monkeypatch.setattr(stats_mod, "read_rows", _fake_read_rows)

        stats = stats_mod.compute_column_statistics(_FakeSession([]), datatable, "status")

        assert stats.data_source == "archive"
        assert stats.row_count == 4
        assert stats.non_null_count == 3
        assert stats.null_count == 1
        assert stats.distinct_non_null_count == 2
        assert stats.duplicate_non_null_count == 1
        assert stats.min_value == "draft"
        assert stats.max_value == "published"
        assert stats.sample_values == ["draft", "published"]
        assert stats.duplicate_value_sample == ["draft"]

    def test_unknown_column_rejected(self) -> None:
        datatable = _datatable(columns=["alpha"])

        with pytest.raises(stats_mod.ColumnStatsError, match="not registered"):
            stats_mod.compute_column_statistics(_FakeSession([]), datatable, "beta")

    def test_unsafe_table_name_rejected(self) -> None:
        datatable = _datatable(columns=["alpha"], pg_table_name="bad;drop")

        with pytest.raises(stats_mod.ColumnStatsError, match="unsafe pg_table_name"):
            stats_mod.compute_column_statistics(_FakeSession([]), datatable, "alpha")


class TestComputeReferentialIntegrityStatistics:
    def test_transaction_tier_dispatches_to_duckdb_helper(self, monkeypatch) -> None:
        source = _datatable(columns=["project_code"], pg_table_name="data_abcd1234_source")
        target = _datatable(columns=["project_code"], pg_table_name="data_abcd1234_target")
        monkeypatch.setattr(
            stats_mod,
            "read_rows",
            lambda session, datatable, limit=None: SimpleNamespace(source="transaction", rows=[]),
        )
        expected = stats_mod.ReferentialIntegrityStatistics(
            source_column="project_code",
            target_column="project_code",
            source_data_source="transaction",
            target_data_source="transaction",
            checked_row_count=4,
            missing_row_count=2,
            missing_distinct_count=1,
            missing_value_sample=["B"],
        )

        def _fake_duckdb_ref(
            session, source_dt, source_col, target_dt, target_col, *, sample_limit  # noqa: ARG001
        ):
            return expected

        monkeypatch.setattr(stats_mod, "_duckdb_referential_statistics", _fake_duckdb_ref)

        stats = stats_mod.compute_referential_integrity_statistics(
            _FakeSession([]),
            source,
            "project_code",
            target,
            "project_code",
        )

        assert stats is expected
        assert stats.source_data_source == "transaction"
        assert stats.target_data_source == "transaction"
        assert stats.checked_row_count == 4
        assert stats.missing_row_count == 2
        assert stats.missing_distinct_count == 1
        assert stats.missing_value_sample == ["B"]

    def test_archive_referential_stats_support_mixed_sources(self, monkeypatch) -> None:
        source = _datatable(columns=["dept"], pg_table_name="data_abcd1234_source")
        target = _datatable(columns=["dept"], pg_table_name="data_abcd1234_target")

        def _fake_read_rows(session, datatable, limit=None):  # noqa: ARG001
            if datatable.id == source.id and limit == 1:
                return SimpleNamespace(source="archive", rows=[{"dept": "sales"}])
            if datatable.id == target.id and limit == 1:
                return SimpleNamespace(source="transaction", rows=[{"dept": "sales"}])
            if datatable.id == source.id:
                return SimpleNamespace(
                    source="archive",
                    rows=[
                        {"dept": "sales"},
                        {"dept": "support"},
                        {"dept": "support"},
                        {"dept": None},
                    ],
                )
            return SimpleNamespace(source="transaction", rows=[{"dept": "sales"}])

        monkeypatch.setattr(stats_mod, "read_rows", _fake_read_rows)

        stats = stats_mod.compute_referential_integrity_statistics(
            _FakeSession([]),
            source,
            "dept",
            target,
            "dept",
        )

        assert stats.source_data_source == "archive"
        assert stats.target_data_source == "transaction"
        assert stats.checked_row_count == 3
        assert stats.missing_row_count == 2
        assert stats.missing_distinct_count == 1
        assert stats.missing_value_sample == ["support"]
