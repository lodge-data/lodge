"""Adapter schemas widen while approved ontology mappings stay authoritative."""

from __future__ import annotations

from types import SimpleNamespace

import pandas as pd

from backend.modules.ontology.observations.positional import (
    PositionalFeed,
    _feed_mapping_config,
    _reconcile_table_columns,
)


def _feed(**overrides) -> PositionalFeed:
    base = dict(
        entity_type="hive_object",
        entity_display_name="Observed object",
        entity_description="",
        table_display_name="Hive sensor observations",
        source="hive:edge-observers",
        physical_name_hint="hive_observations",
        fix_key=("observer", "entity_key", "observed_at"),
        identity_column="entity_key",
        name_column="label",
        time_series=({"property": "x", "value_column": "x"},),
        properties=(
            {"name": "x", "type": "number"},
            {"name": "place", "type": "string"},
        ),
        mapping_title="Hive observation mapping",
        property_mappings=({"column": "place", "property": "place"},),
    )
    base.update(overrides)
    return PositionalFeed(**base)


class TestColumnReconciliation:
    def test_a_new_column_is_added_to_the_declared_schema(self):
        table = SimpleNamespace(columns=[{"name": "x", "type": "number"}])
        frame = pd.DataFrame([{"x": 1.0, "place": "office"}])
        assert _reconcile_table_columns(table, frame, _feed()) is True
        names = {column["name"] for column in table.columns}
        assert "place" in names, "the batch's new column never reached the schema"

    def test_the_declared_type_comes_from_the_spec(self):
        table = SimpleNamespace(columns=[{"name": "x", "type": "number"}])
        frame = pd.DataFrame([{"x": 1.0, "place": "office"}])
        _reconcile_table_columns(table, frame, _feed())
        place = next(c for c in table.columns if c["name"] == "place")
        assert place["type"] == "string"

    def test_a_historical_column_is_not_silently_removed(self):
        table = SimpleNamespace(
            columns=[
                {"name": "x", "type": "number"},
                {"name": "crop_jpeg_b64", "type": "string"},
            ]
        )
        frame = pd.DataFrame([{"x": 1.0, "place": "office"}])
        assert _reconcile_table_columns(table, frame, _feed()) is True
        names = {column["name"] for column in table.columns}
        assert "crop_jpeg_b64" in names
        assert "x" in names and "place" in names

    def test_structural_columns_are_never_pruned(self):
        # The identity, name and key columns hold the table together even on a
        # batch that happens not to carry one of them.
        table = SimpleNamespace(
            columns=[
                {"name": "entity_key", "type": "string"},
                {"name": "label", "type": "string"},
                {"name": "observer", "type": "string"},
                {"name": "observed_at", "type": "string"},
                {"name": "__row_id", "type": "string"},
            ]
        )
        frame = pd.DataFrame([{"x": 1.0}])
        _reconcile_table_columns(table, frame, _feed())
        names = {column["name"] for column in table.columns}
        for structural in ("entity_key", "label", "observer", "observed_at", "__row_id"):
            assert structural in names, f"{structural} was pruned"

    def test_an_unchanged_schema_reports_no_work(self):
        table = SimpleNamespace(
            columns=[{"name": "x", "type": "number"}, {"name": "place", "type": "string"}]
        )
        frame = pd.DataFrame([{"x": 1.0, "place": "office"}])
        assert _reconcile_table_columns(table, frame, _feed()) is False


class TestMappingBootstrap:
    def test_observation_bindings_are_seeded_into_the_approved_mapping(self):
        binding = {
            "state": {
                "value_column": "status",
                "observed_at_column": "observed_at",
                "value_to_state": {"online": "ready"},
            }
        }
        config = _feed_mapping_config(_feed(observation_bindings=binding))
        assert config["observation_bindings"] == binding

    def test_no_binding_key_is_invented_for_an_unbound_feed(self):
        assert "observation_bindings" not in _feed_mapping_config(_feed())
