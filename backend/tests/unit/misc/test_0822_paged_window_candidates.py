"""The migration can only extend the exact reviewed candidate definition."""

import importlib

import pytest

candidate_migration = importlib.import_module(
    "backend.migrations.versions.0822_paged_window_candidates"
)


@pytest.mark.parametrize("source", ["missing", "target target"])
def test_migration_refuses_unexpected_frozen_definition(source):
    with pytest.raises(RuntimeError, match="Unexpected window candidate definition"):
        candidate_migration._replace_once(source, "target", "replacement")


def test_paged_definition_has_cursor_order_and_reviewed_security_guards():
    definition = candidate_migration._definition()
    assert "p_after IS NULL OR source.id > p_after" in definition
    assert "ORDER BY 2 NULLS FIRST LIMIT p_limit" in definition
    assert definition.count("lodge_private.indexed_timeseries_policy_valid()") == 2
    assert "REVOKE ALL ON FUNCTION public.lodge_paged_window_timeseries_candidates" in definition
