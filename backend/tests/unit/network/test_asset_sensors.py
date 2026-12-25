"""Tests for the sensor decorator, registry, and match/trigger logic."""

from __future__ import annotations

import pytest

from backend.modules.asset_graph import (
    SensorAlreadyRegisteredError,
    SensorNotFoundError,
    _clear_sensor_registry,
    all_sensors,
    get_sensor,
    matches,
    sensor,
    sensors_triggered_by,
)

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _reset():
    _clear_sensor_registry()
    yield
    _clear_sensor_registry()


def _noop():
    return None


class TestRegistration:
    def test_registers_with_triggers_and_targets(self) -> None:
        @sensor(
            name="hydrate-on-sync",
            triggers=["connector.*.sync_complete"],
            targets=["cached_stats"],
        )
        def _s():
            return _noop()

        defn = get_sensor("hydrate-on-sync")
        assert defn.name == "hydrate-on-sync"
        assert defn.verb_patterns == ("connector.*.sync_complete",)
        assert defn.targets == frozenset({"cached_stats"})

    def test_double_register_rejected(self) -> None:
        @sensor(name="s", triggers=["x"], targets=["a"])
        def _s():
            return _noop()

        with pytest.raises(SensorAlreadyRegisteredError):

            @sensor(name="s", triggers=["y"], targets=["b"])
            def _t():
                return _noop()

    def test_empty_triggers_rejected(self) -> None:
        with pytest.raises(ValueError, match="trigger"):

            @sensor(name="s", triggers=[], targets=["a"])
            def _s():
                return _noop()

    def test_empty_targets_rejected(self) -> None:
        with pytest.raises(ValueError, match="target"):

            @sensor(name="s", triggers=["x"], targets=[])
            def _s():
                return _noop()

    def test_invalid_target_key_rejected(self) -> None:
        with pytest.raises(ValueError, match="Invalid asset key"):

            @sensor(name="s", triggers=["x"], targets=["bad key"])
            def _s():
                return _noop()

    def test_missing_lookup_raises_typed_error(self) -> None:
        with pytest.raises(SensorNotFoundError):
            get_sensor("not_registered")


class TestAllSensors:
    def test_name_sorted_deterministic(self) -> None:
        @sensor(name="zeta", triggers=["z"], targets=["a"])
        def _z():
            return _noop()

        @sensor(name="alpha", triggers=["a"], targets=["a"])
        def _a():
            return _noop()

        @sensor(name="mu", triggers=["m"], targets=["a"])
        def _m():
            return _noop()

        names = [s.name for s in all_sensors()]
        assert names == ["alpha", "mu", "zeta"]


class TestMatches:
    def test_literal_verb_matches(self) -> None:
        assert matches("connector.drive.sync_complete", ("connector.drive.sync_complete",))

    def test_glob_matches_wildcard(self) -> None:
        assert matches(
            "connector.drive.sync_complete",
            ("connector.*.sync_complete",),
        )

    def test_no_match_returns_false(self) -> None:
        assert not matches("asset.tag.added", ("connector.*",))

    def test_case_sensitive(self) -> None:
        # fnmatchcase — not fnmatch. "Verb" and "verb" are
        # distinct. Prevents a pattern like "Project.*" silently
        # matching "project.created" at some case-mashing layer.
        assert not matches("project.created", ("Project.*",))

    def test_empty_patterns_returns_false(self) -> None:
        # Defensive — the decorator rejects empty triggers, but
        # a direct SensorDefinition caller could bypass. matches
        # must return False rather than crash.
        assert not matches("anything", ())


class TestSensorsTriggeredBy:
    def test_union_across_sensors(self) -> None:
        @sensor(name="s1", triggers=["asset.tag.*"], targets=["cache_a"])
        def _s1():
            return _noop()

        @sensor(name="s2", triggers=["asset.*"], targets=["cache_b"])
        def _s2():
            return _noop()

        # Event fires BOTH sensors — return the union.
        assert sensors_triggered_by(["asset.tag.added"]) == ("cache_a", "cache_b")

    def test_dedup_across_same_target(self) -> None:
        @sensor(name="s1", triggers=["a"], targets=["x"])
        def _s1():
            return _noop()

        @sensor(name="s2", triggers=["b"], targets=["x"])
        def _s2():
            return _noop()

        # Both fire but both target x — only one x in the result.
        assert sensors_triggered_by(["a", "b"]) == ("x",)

    def test_empty_events_returns_empty(self) -> None:
        @sensor(name="s1", triggers=["*"], targets=["x"])
        def _s1():
            return _noop()

        assert sensors_triggered_by([]) == ()

    def test_no_matching_sensor_returns_empty(self) -> None:
        @sensor(name="s1", triggers=["foo.*"], targets=["x"])
        def _s1():
            return _noop()

        assert sensors_triggered_by(["bar.something"]) == ()

    def test_result_is_sorted(self) -> None:
        @sensor(name="s1", triggers=["*"], targets=["z.asset", "a.asset", "m.asset"])
        def _s1():
            return _noop()

        assert sensors_triggered_by(["anything"]) == ("a.asset", "m.asset", "z.asset")

    def test_explicit_sensors_iterable_scoped(self) -> None:
        @sensor(name="s1", triggers=["*"], targets=["x"])
        def _s1():
            return _noop()

        @sensor(name="s2", triggers=["*"], targets=["y"])
        def _s2():
            return _noop()

        # Scoped to a single sensor — s2's target not returned.
        scoped = sensors_triggered_by(["verb"], sensors=[get_sensor("s1")])
        assert scoped == ("x",)


class TestSensorStopsAfterFirstMatch:
    def test_one_pattern_match_fires_sensor_once(self) -> None:
        # A sensor with multiple triggers must fire its targets
        # once even when multiple event verbs match — not N-times-
        # deduped. The dedup happens via set semantics upstream
        # anyway, but we also break out of the inner loop early.
        fire_count = {"n": 0}

        @sensor(name="s", triggers=["a.*", "b.*"], targets=["out"])
        def _s():
            fire_count["n"] += 1
            return _noop()

        # Two events that BOTH match — only one target emitted.
        result = sensors_triggered_by(["a.one", "b.two"])
        assert result == ("out",)
