"""Unit coverage for typed property-filter parsing and clause building."""

from __future__ import annotations

import json
import uuid

import pytest
from sqlalchemy.dialects import postgresql

from backend.models.knowledge.ontology_property_definitions import OntologyPropertyDefinition
from backend.modules.ontology.property_filters import (
    MAX_PROPERTY_FILTERS,
    SHORT_TEXT_INDEX_BYTES,
    PropertyFilter,
    build_property_filter_clause,
    parse_property_filters,
    property_filter_text_clauses,
)

PROJECT_ID = uuid.uuid4()
TENANT_ID = uuid.uuid4()


def _definitions() -> dict[str, OntologyPropertyDefinition]:
    def _definition(name: str, value_type: str) -> OntologyPropertyDefinition:
        return OntologyPropertyDefinition(
            tenant_id=TENANT_ID,
            project_id=PROJECT_ID,
            name=name,
            value_type=value_type,
        )

    return {
        "state": _definition("state", "string"),
        "tier": _definition("tier", "enum"),
        "enrollment": _definition("enrollment", "number"),
        "founded": _definition("founded", "date"),
        "accredited": _definition("accredited", "boolean"),
    }


# ---------------------------------------------------------------------------
# parse_property_filters
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("state:eq:WI", PropertyFilter(key="state", op="eq", values=["WI"])),
        ("state:neq:WI", PropertyFilter(key="state", op="neq", values=["WI"])),
        (
            "name:contains:academy",
            PropertyFilter(key="name", op="contains", values=["academy"]),
        ),
        (
            "state:in:WI,IL,MN",
            PropertyFilter(key="state", op="in", values=["WI", "IL", "MN"]),
        ),
        ("enrollment:gt:100", PropertyFilter(key="enrollment", op="gt", values=["100"])),
        ("enrollment:gte:100", PropertyFilter(key="enrollment", op="gte", values=["100"])),
        ("enrollment:lt:100", PropertyFilter(key="enrollment", op="lt", values=["100"])),
        ("enrollment:lte:100", PropertyFilter(key="enrollment", op="lte", values=["100"])),
        (
            "enrollment:between:100:200",
            PropertyFilter(key="enrollment", op="between", values=["100", "200"]),
        ),
        ("state:exists", PropertyFilter(key="state", op="exists", values=[])),
        # Percent-encoded delimiters inside values round-trip.
        (
            "city:in:Madison%2C%20WI,Chicago",
            PropertyFilter(key="city", op="in", values=["Madison, WI", "Chicago"]),
        ),
        (
            "note:eq:a%3Ab",
            PropertyFilter(key="note", op="eq", values=["a:b"]),
        ),
    ],
)
def test_parse_valid_filters(raw: str, expected: PropertyFilter) -> None:
    assert parse_property_filters([raw]) == [expected]


def test_parse_preserves_order_across_params() -> None:
    parsed = parse_property_filters(["state:eq:WI", "enrollment:gt:100"])

    assert [item.key for item in parsed] == ["state", "enrollment"]


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "state",
        ":eq:WI",
        "state:sideways:WI",
        "state:eq",
        "state:eq:",
        "state:in:",
        "state:in:,",
        "enrollment:between:100",
        "enrollment:between:100:200:300",
        "enrollment:between::200",
        "state:exists:unexpected",
    ],
)
def test_parse_malformed_filters_raise(raw: str) -> None:
    with pytest.raises(ValueError):
        parse_property_filters([raw])


def test_parse_caps_filter_count() -> None:
    at_cap = ["state:eq:WI"] * MAX_PROPERTY_FILTERS

    assert len(parse_property_filters(at_cap)) == MAX_PROPERTY_FILTERS
    with pytest.raises(ValueError, match="Too many property filters"):
        parse_property_filters(at_cap + ["state:eq:WI"])


# ---------------------------------------------------------------------------
# build_property_filter_clause (ORM EXISTS clauses)
# ---------------------------------------------------------------------------


def _compiled(clause) -> str:
    return str(
        clause.compile(
            dialect=postgresql.dialect(),
            compile_kwargs={"literal_binds": True},
        )
    )


def _single_clause_sql(property_filter: PropertyFilter, *, target: str = "entity") -> str:
    clauses = build_property_filter_clause(
        [property_filter],
        target=target,  # type: ignore[arg-type]
        project_id=PROJECT_ID,
        tenant_id=TENANT_ID,
        definitions_by_name=_definitions(),
    )
    assert len(clauses) == 1
    return _compiled(clauses[0])


def test_string_filter_probes_value_text() -> None:
    sql = _single_clause_sql(PropertyFilter(key="state", op="eq", values=["WI"]))

    assert "EXISTS" in sql
    assert "ontology_property_values" in sql
    assert "lodge_property_value_candidate_ids" in sql
    assert "'value_text', 'eq', CAST('[\"WI\"]' AS JSONB)" in sql
    assert "value_number" not in sql


def test_number_filter_probes_value_number_with_floats() -> None:
    sql = _single_clause_sql(PropertyFilter(key="enrollment", op="between", values=["100", "2000"]))

    assert "'value_number', 'between', CAST('[100.0, 2000.0]' AS JSONB)" in sql
    assert "value_text" not in sql


def test_date_filter_probes_value_date() -> None:
    sql = _single_clause_sql(PropertyFilter(key="founded", op="gte", values=["1900-01-01"]))

    assert "'value_date', 'gte'" in sql
    assert "1900-01-01" in sql


def test_boolean_filter_probes_value_boolean() -> None:
    sql = _single_clause_sql(PropertyFilter(key="accredited", op="eq", values=["true"]))

    assert "'value_boolean', 'eq', CAST('[true]' AS JSONB)" in sql


def test_boolean_eq_accepts_writer_word_set() -> None:
    # The writer parses y/n into value_boolean; the filter side must accept
    # the same words or stored values become unreachable.
    true_sql = _single_clause_sql(PropertyFilter(key="accredited", op="eq", values=["Y"]))
    false_sql = _single_clause_sql(PropertyFilter(key="accredited", op="eq", values=["n"]))

    assert "'value_boolean', 'eq', CAST('[true]' AS JSONB)" in true_sql
    assert "'value_boolean', 'eq', CAST('[false]' AS JSONB)" in false_sql


def test_boolean_in_probes_raw_value_text() -> None:
    # Multi facets serve boolean rows' raw value_text (including unparsed
    # rows), so membership filters match the text form without parsing.
    sql = _single_clause_sql(PropertyFilter(key="accredited", op="in", values=["Y", "unknown"]))
    _fragments, params = property_filter_text_clauses(
        [PropertyFilter(key="accredited", op="in", values=["Y", "unknown"])],
        definitions_by_name=_definitions(),
    )

    assert "'value_text', 'in', CAST('[\"Y\", \"unknown\"]' AS JSONB)" in sql
    assert "lodge_property_value_candidate_ids" in sql
    assert "value_boolean" not in sql
    assert json.loads(params["property_filter_0_values"]) == ["Y", "unknown"]


def test_large_text_filter_preserves_the_complete_value() -> None:
    value = "x" * (SHORT_TEXT_INDEX_BYTES + 1)
    sql = _single_clause_sql(PropertyFilter(key="state", op="eq", values=[value]))

    assert "lodge_property_value_candidate_ids" in sql
    assert f"CAST('[\"{value}\"]' AS JSONB)" in sql


def test_tenant_clause_matches_or_null_for_tenanted_scope() -> None:
    tenanted_sql = _single_clause_sql(PropertyFilter(key="state", op="eq", values=["WI"]))
    null_scope_clauses = build_property_filter_clause(
        [PropertyFilter(key="state", op="eq", values=["WI"])],
        target="entity",
        project_id=PROJECT_ID,
        tenant_id=None,
        definitions_by_name=_definitions(),
    )
    null_scope_sql = _compiled(null_scope_clauses[0])

    # Typed rows synced before a tenant backfill carry NULL while their
    # entity is tenanted; those rows must stay filterable.
    assert "tenant_id IS NULL OR" in tenanted_sql
    assert str(TENANT_ID) in tenanted_sql
    # A NULL-tenant scope stays strict: only NULL-stamped rows match.
    assert "tenant_id IS NULL" in null_scope_sql
    assert "OR" not in null_scope_sql.split("tenant_id IS NULL")[1].split("AND")[0]


def test_unsupported_resolved_op_raises() -> None:
    with pytest.raises(ValueError, match="unsupported op"):
        build_property_filter_clause(
            [PropertyFilter(key="state", op="sideways", values=["WI"])],
            target="entity",
            project_id=PROJECT_ID,
            tenant_id=TENANT_ID,
            definitions_by_name=_definitions(),
        )


def test_contains_always_probes_value_text_with_escaped_ilike() -> None:
    sql = _single_clause_sql(PropertyFilter(key="enrollment", op="contains", values=["50%"]))
    _fragments, params = property_filter_text_clauses(
        [PropertyFilter(key="enrollment", op="contains", values=["50%"])],
        definitions_by_name=_definitions(),
    )

    assert "value_text" in sql
    assert "'contains'" in sql
    # The user's literal ``%`` is escaped inside the bound pattern.
    assert json.loads(params["property_filter_0_values"]) == ["%50\\%%"]


def test_exists_has_no_value_predicate() -> None:
    sql = _single_clause_sql(PropertyFilter(key="state", op="exists", values=[]))

    assert "property_name = 'state'" in sql
    assert "value_text" not in sql
    assert "value_number" not in sql


def test_unknown_key_defaults_to_value_text() -> None:
    sql = _single_clause_sql(PropertyFilter(key="uncatalogued", op="eq", values=["thing"]))

    assert "'value_text', 'eq', CAST('[\"thing\"]' AS JSONB)" in sql


def test_relationship_target_correlates_relationship_id() -> None:
    sql = _single_clause_sql(
        PropertyFilter(key="state", op="eq", values=["WI"]),
        target="relationship",
    )

    assert "relationship_id = entity_relationships.id" in sql


def test_entity_target_correlates_entity_id() -> None:
    sql = _single_clause_sql(PropertyFilter(key="state", op="eq", values=["WI"]))

    assert "entity_id = entities.id" in sql


@pytest.mark.parametrize("bad_value", ["abc", "NaN", "Infinity"])
def test_bad_number_value_raises_value_error(bad_value) -> None:
    with pytest.raises(ValueError, match="expected a number"):
        build_property_filter_clause(
            [PropertyFilter(key="enrollment", op="gt", values=[bad_value])],
            target="entity",
            project_id=PROJECT_ID,
            tenant_id=TENANT_ID,
            definitions_by_name=_definitions(),
        )


def test_bad_date_value_raises_value_error() -> None:
    with pytest.raises(ValueError, match="expected an ISO date"):
        build_property_filter_clause(
            [PropertyFilter(key="founded", op="lt", values=["not-a-date"])],
            target="entity",
            project_id=PROJECT_ID,
            tenant_id=TENANT_ID,
            definitions_by_name=_definitions(),
        )


def test_bad_boolean_value_raises_value_error() -> None:
    with pytest.raises(ValueError, match="expected a boolean"):
        build_property_filter_clause(
            [PropertyFilter(key="accredited", op="eq", values=["maybe"])],
            target="entity",
            project_id=PROJECT_ID,
            tenant_id=TENANT_ID,
            definitions_by_name=_definitions(),
        )


# ---------------------------------------------------------------------------
# property_filter_text_clauses (raw-SQL fragments)
# ---------------------------------------------------------------------------


def test_text_clauses_bind_values_and_pick_typed_columns() -> None:
    fragments, params = property_filter_text_clauses(
        [
            PropertyFilter(key="state", op="in", values=["WI", "IL"]),
            PropertyFilter(key="enrollment", op="between", values=["100", "2000"]),
            PropertyFilter(key="founded", op="lte", values=["1950-06-30"]),
            PropertyFilter(key="state", op="exists", values=[]),
        ],
        definitions_by_name=_definitions(),
    )

    assert len(fragments) == 4
    for index, (column, operator, values) in enumerate(
        [
            ("value_text", "in", ["WI", "IL"]),
            ("value_number", "between", [100.0, 2000.0]),
            ("value_date", "lte", ["1950-06-30"]),
        ]
    ):
        assert "lodge_property_value_candidate_ids" in fragments[index]
        assert params[f"property_filter_{index}_column"] == column
        assert params[f"property_filter_{index}_operator"] == operator
        assert json.loads(params[f"property_filter_{index}_values"]) == values
    assert "lodge_property_value_candidate_ids" not in fragments[3]
    assert params["property_filter_3_key"] == "state"
    # Values never appear in the SQL text itself.
    for fragment in fragments:
        assert "WI" not in fragment
        assert "2000" not in fragment
        assert "1950" not in fragment


def test_scoped_probes_keep_values_and_guards_without_changing_default_planning() -> None:
    options = dict(definitions_by_name=_definitions())
    filters = parse_property_filters(["state:eq:WI", "enrollment:gt:100"])
    ordinary, ordinary_params = property_filter_text_clauses(filters, **options)
    scoped, scoped_params = property_filter_text_clauses(
        filters, preserve_entity_scope=True, **options
    )
    assert scoped_params["property_filter_0_scoped_value"] == "WI"
    assert scoped_params["property_filter_1_scoped_value"] == 100.0
    assert json.loads(ordinary_params["property_filter_0_values"]) == ["WI"]
    for normal, bounded in zip(ordinary, scoped, strict=True):
        assert "OFFSET 0" not in normal
        assert "OFFSET 0" in bounded
        assert "lodge_property_value_candidate_ids" in normal
        assert "lodge_property_value_candidate_ids" not in bounded
        assert "property_value_" in bounded
        assert "tenant_id = :tenant_id" in bounded


def test_set_based_text_clauses_scan_a_bound_entity_scope() -> None:
    filters = parse_property_filters(["state:eq:WI", "enrollment:not_in:100,200"])
    fragments, params = property_filter_text_clauses(
        filters,
        definitions_by_name=_definitions(),
        set_based_entity_ids_param="entity_ids",
    )

    assert "entity_row.id IN (" in fragments[0]
    assert "SELECT property_value_0.entity_id" in fragments[0]
    assert "JOIN entities property_filter_entity_0" in fragments[0]
    assert "property_value_0.entity_id = ANY(" in fragments[0]
    assert "CAST(:entity_ids AS uuid[])" in fragments[0]
    assert "property_filter_entity_0.project_id = :project_id" in fragments[0]
    assert "entity_row.id NOT IN (" in fragments[1]
    assert "OFFSET 0" not in "\n".join(fragments)
    assert params["property_filter_0_scoped_value"] == "WI"


def test_set_based_text_clauses_reject_unsafe_or_conflicting_planning() -> None:
    options = dict(
        filters=parse_property_filters(["state:eq:WI"]),
        definitions_by_name=_definitions(),
    )
    with pytest.raises(ValueError, match="bind parameter"):
        property_filter_text_clauses(
            **options, set_based_entity_ids_param="entity_ids); DROP TABLE entities--"
        )
    with pytest.raises(ValueError, match="mutually exclusive"):
        property_filter_text_clauses(
            **options,
            preserve_entity_scope=True,
            set_based_entity_ids_param="entity_ids",
        )


def test_text_clauses_correlate_configurable_entity_alias() -> None:
    fragments, _params = property_filter_text_clauses(
        [PropertyFilter(key="state", op="eq", values=["WI"])],
        definitions_by_name=_definitions(),
        entity_alias="entity_row",
    )

    assert "property_value_0.entity_id = entity_row.id" in fragments[0]


def test_text_clauses_reject_unsafe_entity_alias() -> None:
    with pytest.raises(ValueError, match="entity alias"):
        property_filter_text_clauses(
            [PropertyFilter(key="state", op="eq", values=["WI"])],
            definitions_by_name=_definitions(),
            entity_alias="entity_row; DROP TABLE entities--",
        )


def test_text_clauses_reject_unsafe_operation_scope() -> None:
    with pytest.raises(ValueError, match="operation entity scope"):
        property_filter_text_clauses(
            [PropertyFilter(key="state", op="eq", values=["WI"])],
            definitions_by_name=_definitions(),
            operation_entity_cte="scoped; DROP TABLE entities--",
        )


def test_text_clauses_tenant_predicate_matches_or_null() -> None:
    fragments, _params = property_filter_text_clauses(
        [PropertyFilter(key="state", op="eq", values=["WI"])],
        definitions_by_name=_definitions(),
    )

    collapsed = " ".join(fragments[0].split())
    assert (
        "(property_value_0.tenant_id IS NULL OR property_value_0.tenant_id = :tenant_id)"
    ) in collapsed
