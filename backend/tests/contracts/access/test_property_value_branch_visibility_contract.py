"""Derived property readers must apply the shared branch overlay boundary."""

import ast
import inspect

import pytest

from backend.api.network.entity_facets import projected_property_facets
from backend.modules.ontology.entity_ordering import ordering_sql
from backend.modules.ontology.property_filters import (
    build_property_filter_clause,
    property_filter_text_clauses,
)
from backend.modules.ontology.property_values.entity_lookup import resolve_entity_property_key
from backend.modules.ontology.property_values.facets import _property_value_scope
from backend.modules.ontology.property_values.scope import visible_facet_property_clause

pytestmark = pytest.mark.contract


@pytest.mark.parametrize(
    "reader,required_helper",
    [
        (build_property_filter_clause, "visible_property_clause"),
        (property_filter_text_clauses, "visible_property_sql"),
        (ordering_sql, "visible_property_sql"),
        (_property_value_scope, "visible_facet_property_clause"),
        (projected_property_facets, "visible_property_sql"),
        (resolve_entity_property_key, "visible_property_clause"),
    ],
)
def test_property_reader_uses_reviewed_branch_visibility(reader, required_helper):
    tree = ast.parse(inspect.getsource(reader))
    calls = {
        node.func.id
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
    }
    assert required_helper in calls


def test_facet_branch_visibility_includes_the_shared_property_boundary():
    tree = ast.parse(inspect.getsource(visible_facet_property_clause))
    calls = {
        node.func.id
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
    }
    assert "visible_property_clause" in calls
