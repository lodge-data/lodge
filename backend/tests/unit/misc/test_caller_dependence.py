"""The caller-dependence predicate covers everything the read-gating SQL consults.

A response cache may serve one caller's bytes to another only when nothing that
withholds or re-orders a read can apply. Immutable access tuples govern record,
property, and operation admission. Enabled classification rules and transient
record holds can already hide content before the first tuple exists, so they also
fence shared responses. These tests rebuild the SQL from the readers' builders
and fail when a guard consults a function the predicate does not cover.
"""

from __future__ import annotations

import re

import pytest

from backend.modules.assets.types import AssetKind
from backend.modules.ontology.entity_ordering import EntityOrder, ordering_sql
from backend.modules.ontology.property_filter_parsing import PropertyFilter
from backend.modules.ontology.property_filters import (
    PROJECT_ENTITY_IDS_SQL,
    PROJECT_RELATIONSHIP_IDS_SQL,
    property_filter_text_clauses,
)
from backend.modules.ontology.read_models.revision_relationship_candidates import (
    canonical_relationship_ctes_sql,
)
from backend.modules.permissions.data_access.caller_dependence import (
    CALLER_DEPENDENCE_COLUMNS,
    CALLER_DEPENDENCE_REASONS,
    GATING_TABLES,
    GRAPH_DEPENDENCE_COLUMNS,
    RELATIONSHIP_DEPENDENCE_COLUMNS,
    caller_dependence_select,
    graph_dependence_select,
)
from backend.modules.permissions.data_access.operation_gate import operation_admitted_sql

_TABLE = re.compile(r"\b(?:FROM|JOIN)\s+([a-z_][a-z0-9_]*)", re.I)
_FUNCTION = re.compile(r"\b(lodge_[a-z0-9_]+)\s*\(", re.I)
_OPERATIONS = ("read", "write", "export", "embed", "agent", "aggregate")
#: Tables the legacy gates read. None may reappear in a read guard.
_RETIRED_TABLES = {
    "access_marking_assignments",
    "access_marking_eligibilities",
    "subject_scope_policies",
    "subject_assignments",
    "principal_subject_bindings",
}
#: Functions a read guard may call, covered by tuples, rules, and holds.
#: ``lodge_access_operations_may_deny`` reads only the holds and operation rule
#: contributions that ``lodge_denied_access_operations`` reads.
_ACCESS_STATE_FUNCTIONS = {
    "lodge_access_operations_may_deny",
    "lodge_denied_access_operations",
    "lodge_access_held_ids",
}


def _gating_sql() -> list[str]:
    statements: list[str] = []
    for operation in _OPERATIONS:
        for kind, candidates in (
            (AssetKind.ENTITY, PROJECT_ENTITY_IDS_SQL),
            (AssetKind.RELATIONSHIP, PROJECT_RELATIONSHIP_IDS_SQL),
        ):
            predicate, _ = operation_admitted_sql(
                kind=kind,
                id_sql="row.id",
                candidate_ids_sql=candidates,
                operation=operation,  # type: ignore[arg-type]
                prefix="probe",
                property_param="key",
            )
            statements.append(predicate)
        fragments, _ = property_filter_text_clauses(
            [PropertyFilter(key="status", op="eq", values=["open"])],
            definitions_by_name={},
            operation=operation,  # type: ignore[arg-type]
        )
        statements.extend(fragments)
        order = EntityOrder(kind="property", key="status", direction="asc", value_type="string")
        statements.append(ordering_sql(order, None, operation=operation).join)  # type: ignore[arg-type]
        statements.append(
            canonical_relationship_ctes_sql(
                per_requested_entity=False,
                operation=operation,  # type: ignore[arg-type]
            )
        )
    return statements


def test_read_guards_consult_only_covered_access_functions() -> None:
    called = {name.lower() for sql in _gating_sql() for name in _FUNCTION.findall(sql)}
    access = {name for name in called if "access" in name}

    assert access <= _ACCESS_STATE_FUNCTIONS, (
        "A read guard calls an access function the caller-dependence predicate does not "
        f"cover: {sorted(access - _ACCESS_STATE_FUNCTIONS)}"
    )


def test_no_read_guard_consults_a_retired_legacy_table() -> None:
    consulted = {name.lower() for sql in _gating_sql() for name in _TABLE.findall(sql)}

    assert not consulted & _RETIRED_TABLES, sorted(consulted & _RETIRED_TABLES)


@pytest.mark.parametrize("operation", _OPERATIONS)
def test_a_signed_in_read_adds_no_operation_guard(operation: str) -> None:
    predicate, params = operation_admitted_sql(
        kind=AssetKind.ENTITY,
        id_sql="row.id",
        candidate_ids_sql=PROJECT_ENTITY_IDS_SQL,
        operation=operation,  # type: ignore[arg-type]
        prefix="probe",
    )
    if operation == "read":
        assert (predicate, params) == ("TRUE", {})
    else:
        assert "lodge_denied_access_operations" in predicate
        assert params["probe_operations"] == [operation]


def test_the_probe_covers_classification_and_transient_holds() -> None:
    assert GATING_TABLES == {
        "access_tuples": "probed",
        "access_rules": "probed",
        "access_record_holds": "probed",
        "entity_relationships": "probed",
        "relationship_type_definitions": "probed",
        "network_graph_projection_nodes": "probed",
    }
    assert CALLER_DEPENDENCE_COLUMNS == {
        "record_access": "lodge_project_has_access_tuples(:project_id)",
        "cross_project_links": "lodge_project_has_cross_project_links(:project_id)",
    }
    assert caller_dependence_select() == (
        "lodge_project_has_access_tuples(:project_id) AS record_access,\n      "
        "lodge_project_has_cross_project_links(:project_id) AS cross_project_links"
    )


def test_every_probe_has_a_reason_and_relationships_need_no_extra_probe() -> None:
    assert set(CALLER_DEPENDENCE_COLUMNS) == set(CALLER_DEPENDENCE_REASONS)
    assert RELATIONSHIP_DEPENDENCE_COLUMNS == {}
    assert caller_dependence_select(relationships=True) == caller_dependence_select()


def test_graph_reads_ask_the_live_graph_probe_and_the_cache_keeps_the_project_wide_one() -> None:
    # Graph readers ask whether a graph record is restricted now; the response
    # cache, whose reads also join tables, mappings and sources, still asks
    # whether the project ever interned a tuple.
    assert GRAPH_DEPENDENCE_COLUMNS == {
        "graph_restrictions": "lodge_project_has_graph_restrictions(:project_id)",
        "cross_project_links": CALLER_DEPENDENCE_COLUMNS["cross_project_links"],
    }
    assert graph_dependence_select() == (
        "lodge_project_has_graph_restrictions(:project_id) AS graph_restrictions,\n      "
        "lodge_project_has_cross_project_links(:project_id) AS cross_project_links"
    )
    assert "lodge_project_has_graph_restrictions" not in caller_dependence_select()
