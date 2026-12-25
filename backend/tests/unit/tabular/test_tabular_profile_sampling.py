"""The ontology profiler reads one bounded sample per table."""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from types import SimpleNamespace

import pyarrow as pa
import pytest

import backend.modules.ontology.tabular_mapping.profile as profile_mod
import backend.modules.quality.column_stats as stats_mod
from backend.models.tables.data_tables import DataTable

pytestmark = pytest.mark.unit


def _datatable(*, name: str, columns: list[str], rows: int, pg_table_name: str) -> DataTable:
    return DataTable(
        id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        display_name=name,
        pg_table_name=pg_table_name,
        columns=[{"name": column, "type": "TEXT"} for column in columns],
        row_count=rows,
        source_filename=f"{name}.csv",
    )


class _NoDBSession:
    def execute(self, *args, **kwargs):  # noqa: ARG002
        raise AssertionError("the profiler must not query Postgres for column statistics")

    def add(self, obj) -> None:  # noqa: ARG002
        return None

    def flush(self) -> None:
        return None

    def get(self, *args, **kwargs):  # noqa: ARG002
        return None


def _quiet_events(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(profile_mod, "publish_and_persist", lambda *a, **k: None)
    monkeypatch.setattr(profile_mod, "build_domain_event", lambda **k: k)
    monkeypatch.setattr(profile_mod, "schema_fingerprint", lambda dt: "fp")
    monkeypatch.setattr(profile_mod, "_project_tables", lambda *a, **k: [])


def test_sampled_text_corrects_inferred_numeric_type_but_respects_overrides() -> None:
    from backend.modules.ontology.tabular_mapping.profile_columns import (
        reconcile_sampled_column_types,
    )

    columns = {
        "notes": {"name": "notes", "type": "DOUBLE PRECISION"},
        "pinned": {"name": "pinned", "type": "DOUBLE PRECISION"},
        "empty": {"name": "empty", "type": "DOUBLE PRECISION"},
    }
    sample = pa.table({"notes": ["checked"], "pinned": ["1.2"], "empty": [None]})
    result, warnings = reconcile_sampled_column_types(columns, sample, {"pinned": "DOUBLE"})
    assert result["notes"]["type"] == "TEXT"
    assert result["pinned"]["type"] == "DOUBLE PRECISION"
    assert result["empty"]["type"] == "DOUBLE PRECISION"
    assert columns["notes"]["type"] == "DOUBLE PRECISION"
    assert len(warnings) == 1 and "notes" in warnings[0]


def test_profiler_persists_nested_timestamp_evidence(monkeypatch: pytest.MonkeyPatch) -> None:
    _quiet_events(monkeypatch)
    instant = datetime(2025, 1, 2, 3, 4, tzinfo=timezone.utc)
    table = _datatable(
        name="Evidence",
        columns=["dates", "details"],
        rows=2,
        pg_table_name="data_abcd1234_evidence",
    )
    sample = pa.table(
        {
            "dates": [[instant, None], [instant, None]],
            "details": [{"observed": instant}, {"observed": instant}],
        }
    )
    monkeypatch.setattr(profile_mod, "read_datatable_sample", lambda *a, **k: sample)

    class PersistingSession(_NoDBSession):
        def add(self, obj):
            json.dumps(obj.column_profiles, allow_nan=False)

    profile = profile_mod.profile_datatable_for_ontology(
        PersistingSession(), datatable=table, tenant_id=None
    )
    columns = {column["name"]: column for column in profile.column_profiles}
    values = columns["dates"]["sample_values"]
    assert len(values) == 1 and values[0][1] is None
    assert datetime.fromisoformat(values[0][0]) == instant
    assert columns["dates"]["duplicate_value_sample"] == values
    details = columns["details"]["sample_values"]
    assert len(details) == 1
    assert datetime.fromisoformat(details[0]["observed"]) == instant


def test_profiler_reads_the_table_once_for_every_column(monkeypatch: pytest.MonkeyPatch) -> None:
    _quiet_events(monkeypatch)
    columns = [f"stat_{index}" for index in range(40)] + ["game_id"]
    table = _datatable(
        name="Box", columns=columns, rows=1_450_000, pg_table_name="data_abcd1234_box"
    )
    reads: list[tuple[uuid.UUID, int]] = []

    def fake_read(session, datatable, *, row_cap):  # noqa: ARG001
        reads.append((datatable.id, row_cap))
        data = {name: [index % 7 or None for index in range(100)] for name in columns}
        data["game_id"] = [f"g{index % 25}" for index in range(100)]
        return pa.table(data)

    monkeypatch.setattr(profile_mod, "read_datatable_sample", fake_read)

    profile = profile_mod.profile_datatable_for_ontology(
        _NoDBSession(), datatable=table, tenant_id=None
    )

    assert reads == [(table.id, profile_mod.profile_sample_rows(table))]
    assert len(profile.column_profiles) == len(columns)
    assert profile.row_count == 1_450_000
    by_name = {column["name"]: column for column in profile.column_profiles}
    assert by_name["game_id"]["distinct_non_null_count"] == 25
    assert by_name["stat_0"]["row_count"] == 100
    assert by_name["stat_0"]["null_rate"] == pytest.approx(15 / 100)
    assert by_name["stat_0"]["measured"] is True
    assert profile.warnings == []
    # 100 sampled rows of 1.45M: uniqueness in the sample is not a key.
    assert profile.candidate_keys == []


def test_relationship_discovery_samples_each_target_once(monkeypatch: pytest.MonkeyPatch) -> None:
    _quiet_events(monkeypatch)
    source = _datatable(
        name="Player Box",
        columns=["player_id", "game_id", "points"],
        rows=10,
        pg_table_name="data_abcd1234_pbox",
    )
    players = _datatable(
        name="Players", columns=["player_id"], rows=5, pg_table_name="data_abcd1234_players"
    )
    games = _datatable(
        name="Games", columns=["game_id"], rows=5, pg_table_name="data_abcd1234_games"
    )
    monkeypatch.setattr(profile_mod, "_project_tables", lambda *a, **k: [players, games])
    monkeypatch.setattr(profile_mod, "latest_tabular_profile", lambda *a, **k: None)
    reads: list[str] = []

    def fake_read(session, datatable, *, row_cap):  # noqa: ARG001
        reads.append(datatable.pg_table_name)
        if datatable is source:
            return pa.table(
                {
                    "player_id": ["p1", "p2", "p3", "p9"],
                    "game_id": ["g1", "g1", "g2", "g2"],
                    "points": [1, 2, 3, 4],
                }
            )
        if datatable is players:
            return pa.table({"player_id": ["p1", "p2", "p3"]})
        return pa.table({"game_id": ["g1", "g2"]})

    monkeypatch.setattr(profile_mod, "read_datatable_sample", fake_read)

    profile = profile_mod.profile_datatable_for_ontology(
        _NoDBSession(), datatable=source, tenant_id=None
    )

    # Two id columns, two targets: every table is read exactly once.
    assert sorted(reads) == ["data_abcd1234_games", "data_abcd1234_pbox", "data_abcd1234_players"]
    found = {
        (c["source_column"], c["target_display_name"]): c for c in profile.candidate_relationships
    }
    assert found[("game_id", "Games")]["coverage"] == 1.0
    assert found[("player_id", "Players")]["coverage"] == pytest.approx(0.75)


def test_manual_mapping_profile_skips_relationship_discovery(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _quiet_events(monkeypatch)
    table = _datatable(name="Box", columns=["game_id"], rows=3, pg_table_name="data_abcd1234_box")
    monkeypatch.setattr(
        profile_mod,
        "read_datatable_sample",
        lambda session, datatable, *, row_cap: pa.table({"game_id": ["a", "b", "c"]}),  # noqa: ARG005
    )
    called = []
    monkeypatch.setattr(profile_mod, "_project_tables", lambda *a, **k: called.append(True) or [])

    profile = profile_mod.profile_datatable_for_ontology(
        _NoDBSession(), datatable=table, tenant_id=None, discover_relationships=False
    )

    assert called == []
    assert profile.candidate_relationships == []
    assert profile_mod.relationship_discovery_was_skipped(profile)
    # The whole 3-row table was sampled, so uniqueness is real evidence.
    assert profile.candidate_keys and profile.candidate_keys[0]["columns"] == ["game_id"]


def test_sample_read_failure_is_a_warning_not_a_hang(monkeypatch: pytest.MonkeyPatch) -> None:
    _quiet_events(monkeypatch)
    table = _datatable(name="Box", columns=["game_id"], rows=3, pg_table_name="data_abcd1234_box")

    def failing_read(session, datatable, *, row_cap):  # noqa: ARG001
        raise stats_mod.ColumnStatsError("no active data files")

    monkeypatch.setattr(profile_mod, "read_datatable_sample", failing_read)

    profile = profile_mod.profile_datatable_for_ontology(
        _NoDBSession(), datatable=table, tenant_id=None
    )

    # The schema still yields a profile entry so proposals can be drafted,
    # marked as unmeasured rather than clean.
    assert [c["name"] for c in profile.column_profiles] == ["game_id"]
    assert profile.column_profiles[0]["measured"] is False
    assert profile.warnings == ["sample: no active data files"]
    assert profile.row_count == 3


def test_read_datatable_sample_caps_native_reads(monkeypatch: pytest.MonkeyPatch) -> None:
    table = _datatable(name="Box", columns=["game_id"], rows=3, pg_table_name="data_abcd1234_box")
    captured: dict[str, object] = {}

    def fake_arrow(session, datatable, *, row_cap):  # noqa: ARG001
        captured["row_cap"] = row_cap
        return pa.table({"game_id": ["a"]})

    monkeypatch.setattr(stats_mod, "read_datatable_arrow", fake_arrow)
    sample = stats_mod.read_datatable_sample(SimpleNamespace(), table, row_cap=17)
    assert captured["row_cap"] == 17
    assert sample.num_rows == 1
    with pytest.raises(stats_mod.ColumnStatsError):
        stats_mod.read_datatable_sample(SimpleNamespace(), table, row_cap=0)


def test_stale_profile_without_discovery_is_refreshed_when_candidates_are_needed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.modules.ontology.tabular_mapping import service as service_mod

    table = _datatable(name="Box", columns=["game_id"], rows=3, pg_table_name="data_abcd1234_box")
    cached = SimpleNamespace(
        schema_fingerprint="fp",
        source_transaction_id=None,
        warnings=[profile_mod.RELATIONSHIP_DISCOVERY_SKIPPED],
    )
    monkeypatch.setattr(service_mod, "schema_fingerprint", lambda dt: "fp")
    monkeypatch.setattr(service_mod, "latest_tabular_profile", lambda *a, **k: cached)
    refreshed: list[bool] = []
    monkeypatch.setattr(
        service_mod,
        "profile_datatable_for_ontology",
        lambda *a, **k: refreshed.append(k["discover_relationships"]) or "fresh",
    )

    assert service_mod.ensure_fresh_profile(None, datatable=table, tenant_id=None) == "fresh"
    assert refreshed == [True]
    # A manual registration is content with the cached profile.
    assert (
        service_mod.ensure_fresh_profile(
            None, datatable=table, tenant_id=None, discover_relationships=False
        )
        is cached
    )


def test_sample_completeness_never_trusts_an_unknown_row_count() -> None:
    complete = profile_mod.sample_is_complete
    assert complete(10, row_cap=100, declared_rows=None)  # read stopped short of the cap
    assert complete(100, row_cap=100, declared_rows=100)
    assert not complete(100, row_cap=100, declared_rows=0)  # metadata not caught up
    assert not complete(100, row_cap=100, declared_rows=None)
    assert not complete(100, row_cap=100, declared_rows=5_000)


def test_one_unaggregatable_column_fails_alone() -> None:
    from backend.core.tables.duckdb import open_duckdb_arrow_session

    table = pa.table({"good": [1, 2, 2], "also_good": ["a", "b", None]})
    with open_duckdb_arrow_session("data_abcd1234_mixed", table) as duck:
        original = duck.query

        def failing_wide(sql, params=None, **kwargs):
            if "non_null_0" in sql or ("MIN(" in sql and '"also_good"' in sql):
                raise stats_mod.DuckDBQueryError("cannot aggregate")
            return original(sql, params, **kwargs)

        duck.query = failing_wide  # type: ignore[method-assign]
        result = stats_mod.sampled_column_statistics(
            duck, alias="data_abcd1234_mixed", column_names=["good", "also_good"]
        )
    assert result.stats["good"].distinct_non_null_count == 2
    assert list(result.errors) == ["also_good"]
