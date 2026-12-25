"""Tests for the Wikidata SPARQL connector source."""

from __future__ import annotations

from typing import Any

import pytest

from backend.core.connectors.sources.registry import SourceRegistry
from backend.core.connectors.sources.wikidata import (
    WikidataConfigError,
    WikidataSource,
    _coerce_query,
    _extract_binding_value,
    _pick_primary_key_var,
    _row_from_binding,
)
from backend.tests.unit.pipelines.wikidata_connector_helpers import SAMPLE_QUERY, binding, config

pytestmark = pytest.mark.unit


# -----------------------------------------------------------------------------
# Registry + spec
# -----------------------------------------------------------------------------


def test_wikidata_is_registered() -> None:
    assert SourceRegistry.get("wikidata") is WikidataSource


def test_spec_requires_query_and_has_no_credentials() -> None:
    spec = WikidataSource.spec()

    assert spec.connector_type == "wikidata"
    assert spec.config_schema["required"] == ["query"]
    assert spec.credentials_schema["properties"]["publishing_token"]["x-lodge-secret"]
    assert not spec.credentials_schema.get("required")


def test_preview_output_kinds_is_tables() -> None:
    assert WikidataSource.preview_output_kinds({}) == ("tables",)


# -----------------------------------------------------------------------------
# Query validation
# -----------------------------------------------------------------------------


def test_select_query_with_prefixes_accepted() -> None:
    q = """PREFIX wd: <http://www.wikidata.org/entity/>
PREFIX wdt: <http://www.wikidata.org/prop/direct/>
SELECT ?item WHERE { ?item wdt:P31 wd:Q5 } LIMIT 5"""

    assert _coerce_query(q).startswith("PREFIX")


def test_select_query_with_leading_comments_accepted() -> None:
    q = """# This query lists humans
SELECT ?item WHERE { ?item wdt:P31 wd:Q5 } LIMIT 5"""

    assert "SELECT" in _coerce_query(q)


@pytest.mark.parametrize(
    "kw",
    ["CONSTRUCT", "DESCRIBE", "ASK", "INSERT", "DELETE"],
)
def test_non_select_queries_rejected(kw: str) -> None:
    q = f"{kw} WHERE {{ ?item wdt:P31 wd:Q5 }}"
    with pytest.raises(WikidataConfigError, match="SELECT"):
        _coerce_query(q)


def test_empty_query_rejected() -> None:
    with pytest.raises(WikidataConfigError, match="not be empty"):
        _coerce_query("")


def test_blank_whitespace_query_rejected() -> None:
    with pytest.raises(WikidataConfigError, match="not be empty"):
        _coerce_query("   \n\t  ")


def test_non_string_query_rejected() -> None:
    with pytest.raises(WikidataConfigError, match="must be a string"):
        _coerce_query(42)


def test_oversized_query_rejected() -> None:
    huge = "SELECT ?x WHERE { ?x ?p ?y } # " + ("a" * 70_000)
    with pytest.raises(WikidataConfigError, match="exceeds"):
        _coerce_query(huge)


# -----------------------------------------------------------------------------
# Construction
# -----------------------------------------------------------------------------


def test_construction_with_defaults_succeeds() -> None:
    source = WikidataSource(credentials={}, config=config())

    assert source._query == SAMPLE_QUERY
    assert source._primary_key_var is None
    assert source._output_table_name == "wikidata_results"
    assert source._max_results == 10_000


def test_primary_key_var_strips_question_mark() -> None:
    source = WikidataSource(credentials={}, config=config(primary_key_var="?city"))

    assert source._primary_key_var == "city"


def test_invalid_primary_key_var_rejected() -> None:
    with pytest.raises(WikidataConfigError, match="primary_key_var"):
        WikidataSource(credentials={}, config=config(primary_key_var="bad-name"))


@pytest.mark.parametrize("bad", [0, 100_001, True, "1000"])
def test_invalid_max_results_rejected(bad: Any) -> None:
    with pytest.raises(WikidataConfigError, match="max_results"):
        WikidataSource(credentials={}, config=config(max_results=bad))


def test_repr_does_not_leak_credentials() -> None:
    source = WikidataSource(credentials={"secret": "never-render"}, config=config())

    assert "never-render" not in repr(source)


# -----------------------------------------------------------------------------
# Binding extraction
# -----------------------------------------------------------------------------


def test_extract_binding_returns_string_for_plain_literal() -> None:
    value = binding("Hello", type_="literal")
    assert _extract_binding_value(value) == "Hello"


def test_extract_binding_returns_string_for_uri() -> None:
    value = binding("http://www.wikidata.org/entity/Q42", type_="uri")
    assert _extract_binding_value(value) == "http://www.wikidata.org/entity/Q42"


def test_extract_binding_returns_int_for_integer_datatype() -> None:
    value = binding(
        "42",
        type_="literal",
        datatype="http://www.w3.org/2001/XMLSchema#integer",
    )
    assert _extract_binding_value(value) == 42


def test_extract_binding_returns_float_for_decimal_datatype() -> None:
    value = binding(
        "3.14",
        type_="literal",
        datatype="http://www.w3.org/2001/XMLSchema#decimal",
    )
    assert _extract_binding_value(value) == pytest.approx(3.14)


def test_extract_binding_returns_bool_for_boolean_datatype() -> None:
    value = binding(
        "true",
        type_="literal",
        datatype="http://www.w3.org/2001/XMLSchema#boolean",
    )
    assert _extract_binding_value(value) is True


def test_extract_binding_returns_none_for_missing_binding() -> None:
    assert _extract_binding_value(None) is None


def test_row_from_binding_includes_unbound_as_none() -> None:
    row_binding = {"item": binding("Q42"), "label": binding("Hello", type_="literal")}
    row = _row_from_binding(
        binding=row_binding,
        variables=["item", "label", "missing"],
        synced_at="2026-05-19T12:00:00+00:00",
    )

    assert row["item"] == "Q42"
    assert row["label"] == "Hello"
    assert row["missing"] is None


# -----------------------------------------------------------------------------
# Primary-key inference
# -----------------------------------------------------------------------------


def test_pick_primary_key_uses_configured_when_present_in_vars() -> None:
    assert _pick_primary_key_var(["city", "pop"], configured="city") == "city"


def test_pick_primary_key_ignores_configured_not_in_vars() -> None:
    """If the operator's configured PK var is misspelled or refers to a
    variable the query doesn't actually project, fall back to inference."""

    assert _pick_primary_key_var(["item", "label"], configured="nonexistent") == "item"


@pytest.mark.parametrize(
    ("variables", "expected"),
    [
        (["item", "label"], "item"),
        (["entity", "name"], "entity"),
        (["id", "count"], "id"),
        (["uri", "value"], "uri"),
    ],
)
def test_pick_primary_key_prefers_common_names(variables: list[str], expected: str) -> None:
    assert _pick_primary_key_var(variables, configured=None) == expected


def test_pick_primary_key_falls_back_to_first_var() -> None:
    assert _pick_primary_key_var(["custom_name", "count"], configured=None) == "custom_name"
