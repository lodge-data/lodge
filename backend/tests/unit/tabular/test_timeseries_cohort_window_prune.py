"""The cohort reads prune by window span, in the form their index can serve.

Correctness is covered by the cohort API tests. What this pins is the SHAPE:
the predicate has to stay written as the two array expressions that
``ix_entity_timeseries_cache_property_window`` indexes, because the obvious
tidy-up -- a plain ``observed_at[1]``, or a helper function -- is not something
the planner can match against that index, and the prune quietly degrades into a
heap filter over TOASTed arrays instead.
"""

from __future__ import annotations

from backend.models.tables.entity_timeseries_cache import EntityTimeSeriesCache
from backend.modules.ontology.timeseries.cohort import _COHORT_SUMMARY_QUERY
from backend.modules.ontology.timeseries.cohort_queries import (
    UNIQUE_SOURCE_COHORT_SUMMARY_QUERY,
)

COHORT_READS = (UNIQUE_SOURCE_COHORT_SUMMARY_QUERY, _COHORT_SUMMARY_QUERY)

LAST_DATED = "(array_remove(observed_at,NULL))[cardinality(array_remove(observed_at,NULL))]"
FIRST_DATED = "(array_remove(observed_at,NULL))[1]"


def _packed(value: object) -> str:
    """Whitespace-free, so rewrapping the predicate cannot fail the test."""

    return "".join(str(value).split())


def _indexed_expressions() -> list[str]:
    index = next(
        candidate
        for candidate in EntityTimeSeriesCache.__table__.indexes
        if candidate.name == "ix_entity_timeseries_cache_property_window"
    )
    return [_packed(element) for element in index.expressions]


def test_the_window_index_still_keys_first_and_last_dated_stamp() -> None:
    expressions = _indexed_expressions()
    assert any(LAST_DATED in expression for expression in expressions), expressions
    assert any(FIRST_DATED in expression for expression in expressions), expressions


def test_both_cohort_reads_derive_the_union_bound_of_the_windows() -> None:
    """The bound is min/max ACROSS the windows, which is what keeps the prune
    conservative. Windows can be disjoint -- two seasons with a gap -- and a row
    landing only in the gap still clears it, to be dropped by the per-window
    join below. That is the point: the prune may never remove a row the window
    join would have kept, so it can only ever test the union."""

    for statement in COHORT_READS:
        sql = _packed(statement)
        assert _packed("span AS MATERIALIZED") in sql
        assert _packed("SELECT min(window_start) AS lo, max(window_end) AS hi FROM windows") in sql
        assert _packed("CROSS JOIN span") in sql


def test_both_cohort_reads_prune_on_that_bound_in_the_indexed_form() -> None:
    for statement in COHORT_READS:
        # The table qualifier dropped, so the assertion reads against the same
        # expression text the index stores.
        sql = _packed(statement).replace("cache.", "")
        assert f"{LAST_DATED}>=span.lo" in sql
        assert f"{FIRST_DATED}<=span.hi" in sql
