"""Tests for the @asset decorator + registry."""

from __future__ import annotations

from datetime import timedelta

import pytest

from backend.modules.asset_graph import (
    AssetAlreadyRegisteredError,
    AssetGraphError,
    AssetNotFoundError,
    _clear_registry,
    all_assets,
    asset,
    get_asset,
)

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _reset():
    _clear_registry()
    yield
    _clear_registry()


class TestRegistration:
    def test_key_defaults_to_function_name(self) -> None:
        @asset()
        def orders_cleaned():
            return []

        assert get_asset("orders_cleaned").compute is orders_cleaned

    def test_explicit_key_overrides_function_name(self) -> None:
        @asset(key="billing.invoices")
        def _invoices():
            return []

        assert get_asset("billing.invoices").key == "billing.invoices"

    def test_function_is_returned_unchanged(self) -> None:
        @asset()
        def count_things():
            return 42

        # Direct call still works — decorator is pure metadata side-effect.
        assert count_things() == 42

    def test_all_assets_sorted_deterministically(self) -> None:
        @asset(key="b")
        def _b():
            return None

        @asset(key="a")
        def _a():
            return None

        @asset(key="c")
        def _c():
            return None

        keys = [a.key for a in all_assets()]
        assert keys == ["a", "b", "c"]


class TestDeps:
    def test_deps_captured_as_frozenset(self) -> None:
        @asset(deps=["orders", "customers"])
        def joined():
            return []

        defn = get_asset("joined")
        assert defn.deps == frozenset({"orders", "customers"})

    def test_self_dep_rejected(self) -> None:
        with pytest.raises(ValueError, match="cannot declare itself"):

            @asset(key="recursive", deps=["recursive"])
            def _fn():
                return None

    def test_invalid_dep_key_rejected(self) -> None:
        with pytest.raises(ValueError, match="Invalid asset key"):

            @asset(deps=["bad key with spaces"])
            def _fn():
                return None


class TestMetadata:
    def test_description_passthrough(self) -> None:
        @asset(description="Daily cleaned orders")
        def orders():
            return []

        assert get_asset("orders").description == "Daily cleaned orders"

    def test_freshness_sla_passthrough(self) -> None:
        @asset(freshness_sla=timedelta(hours=6))
        def hourly_stats():
            return None

        assert get_asset("hourly_stats").freshness_sla == timedelta(hours=6)

    def test_group_passthrough(self) -> None:
        @asset(group="reporting")
        def revenue():
            return None

        assert get_asset("revenue").group == "reporting"


class TestConflict:
    def test_double_register_raises(self) -> None:
        @asset(key="shared")
        def _a():
            return None

        with pytest.raises(AssetAlreadyRegisteredError):

            @asset(key="shared")
            def _b():
                return None


class TestLookup:
    def test_missing_raises(self) -> None:
        with pytest.raises(AssetNotFoundError):
            get_asset("missing")


class TestExceptionTree:
    def test_registered_error_is_asset_graph_error(self) -> None:
        # Prevents `except ValueError` elsewhere from silently
        # swallowing double-registration.
        @asset(key="x")
        def _a():
            return None

        with pytest.raises(AssetGraphError):

            @asset(key="x")
            def _b():
                return None

    def test_not_found_is_not_plain_keyerror(self) -> None:
        # The prior impl inherited KeyError, which any
        # `try: d[k] except KeyError` path would catch generically.
        # Regression guard — AssetNotFoundError must be caught by
        # the dedicated base, not by bare KeyError.
        try:
            get_asset("missing")
        except KeyError:
            pytest.fail("AssetNotFoundError should NOT inherit KeyError")
        except AssetNotFoundError:
            pass


class TestKeyValidation:
    def test_empty_key_rejected(self) -> None:
        with pytest.raises(ValueError):

            @asset(key="")
            def _fn():
                return None

    def test_leading_hyphen_rejected(self) -> None:
        # Must start with alnum — rules out "-bad" and ".bad".
        with pytest.raises(ValueError):

            @asset(key="-nope")
            def _fn():
                return None

    def test_dotted_namespace_allowed(self) -> None:
        @asset(key="billing.q4.invoices")
        def _fn():
            return None

        assert get_asset("billing.q4.invoices").key == "billing.q4.invoices"
