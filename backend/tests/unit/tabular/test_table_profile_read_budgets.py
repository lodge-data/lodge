"""Table profiling enforces shape limits before loading table data."""

from __future__ import annotations

import uuid
from contextlib import nullcontext
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from backend.api.tabular_ontology import profiles as routes
from backend.modules.ontology.tabular_mapping import profile
from backend.modules.quality import column_stats as stats

pytestmark = pytest.mark.unit


def test_profile_sample_uses_cell_budget_for_very_wide_tables() -> None:
    table = SimpleNamespace(columns=[{}] * 6_000)
    rows = profile.profile_sample_rows(table)
    assert rows == 833
    assert rows * len(table.columns) <= stats.MAX_SAMPLE_CELLS


def test_profile_refuses_a_table_wider_than_the_cell_budget() -> None:
    class WideColumns:
        def __len__(self):
            return stats.MAX_SAMPLE_CELLS + 1

    with pytest.raises(stats.ColumnStatsError, match="too wide"):
        profile.profile_sample_rows(SimpleNamespace(columns=WideColumns()))


@pytest.mark.parametrize(("rows", "columns"), [(stats.MAX_SAMPLE_ROWS + 1, 1), (50_000, 101)])
def test_sample_rejects_row_or_cell_excess_before_loading(
    monkeypatch: pytest.MonkeyPatch, rows: int, columns: int
) -> None:
    def no_read(*_args, **_kwargs):
        raise AssertionError("sample data was read")

    monkeypatch.setattr(stats, "read_datatable_arrow", no_read)
    with pytest.raises(stats.ColumnStatsError, match="budget"):
        stats.read_datatable_sample(None, SimpleNamespace(columns=[{}] * columns), row_cap=rows)


@pytest.mark.parametrize("sample_limit", [0, 101, True, 1.5])
@pytest.mark.parametrize("kind", ["column", "referential", "sampled", "profile"])
def test_oversized_or_invalid_sample_limits_are_rejected_before_work(
    monkeypatch: pytest.MonkeyPatch, sample_limit, kind: str
) -> None:
    def no_work(*_args, **_kwargs):
        raise AssertionError("sampling started")

    monkeypatch.setattr(stats, "_resolve_column_name", no_work)
    monkeypatch.setattr(profile, "profile_sample_rows", no_work)
    table = SimpleNamespace(columns=[])
    with pytest.raises(stats.ColumnStatsError, match="sample_limit"):
        if kind == "column":
            stats.compute_column_statistics(None, table, "a", sample_limit=sample_limit)
        elif kind == "referential":
            stats.compute_referential_integrity_statistics(
                None, table, "a", table, "b", sample_limit=sample_limit
            )
        elif kind == "sampled":
            stats.sampled_column_statistics(
                None, alias="table", column_names=[], sample_limit=sample_limit
            )
        else:
            profile.profile_datatable_for_ontology(
                None, datatable=table, tenant_id=None, sample_limit=sample_limit
            )


def test_profile_route_returns_422_on_sample_budget_refusal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(routes, "get_session", lambda: nullcontext(object()))
    monkeypatch.setattr(
        routes,
        "_table_or_404",
        lambda *_args, **_kwargs: (object(), SimpleNamespace(tenant_id=None)),
    )

    def refuse(*_args, **_kwargs):
        raise stats.TableSampleBudgetExceeded("table is too wide for the sample cell budget")

    monkeypatch.setattr(routes, "_profile_datatable_for_ontology", refuse)
    with pytest.raises(HTTPException) as exc:
        routes.create_table_ontology_profile(uuid.uuid4(), sample_limit=20, user=None)
    assert exc.value.status_code == 422
    assert "too wide" in exc.value.detail


def test_profile_does_not_turn_budget_refusal_into_a_partial_profile(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def refuse(*_args, **_kwargs):
        raise stats.TableSampleBudgetExceeded("table sample exceeds its row or cell budget")

    monkeypatch.setattr(profile, "read_datatable_sample", refuse)
    with pytest.raises(stats.TableSampleBudgetExceeded, match="budget"):
        profile.profile_datatable_for_ontology(
            None, datatable=SimpleNamespace(columns=[]), tenant_id=None
        )


def test_sample_budget_boundaries_are_inclusive(monkeypatch: pytest.MonkeyPatch) -> None:
    for limit in (1, 100):
        stats.validate_sample_limit(limit)
    sentinel = object()
    monkeypatch.setattr(stats, "_validate_datatable", lambda _table: None)
    monkeypatch.setattr(stats, "read_datatable_arrow", lambda *_args, **_kwargs: sentinel)
    table = SimpleNamespace(columns=[{}] * 100)
    assert stats.read_datatable_sample(None, table, row_cap=50_000) is sentinel
