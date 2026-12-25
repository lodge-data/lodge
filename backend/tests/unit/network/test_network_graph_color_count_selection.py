"""Color discovery needs declarations, never materialized value counts."""

from types import SimpleNamespace

from backend.core.network.projections.binary import color_property as module


def test_discovery_keeps_numeric_categorical_and_invalid_declarations(monkeypatch):
    monkeypatch.setattr(
        module,
        "_declared_property_types",
        lambda *a, **k: {
            "tier": {"string"},
            "capacity": {"number"},
            "mixed": {"number", "string"},
        },
    )

    class NoValueReads:
        def execute(self, *args, **kwargs):
            raise AssertionError("discovery must not query values")

    options = {
        o.key: o
        for o in module.color_property_options(NoValueReads(), projection=SimpleNamespace())
    }
    assert options["tier"].colorable
    assert options["tier"].distinct_count is None
    assert options["capacity"].colorable
    assert options["capacity"].distinct_count is None
    assert not options["mixed"].colorable
