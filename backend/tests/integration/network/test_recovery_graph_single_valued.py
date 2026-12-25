"""Recovery's source graph keeps the latest row of a single-valued relationship."""
# ruff: noqa: F811

import uuid
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from backend.models.knowledge.relationship_type_definitions import RelationshipTypeDefinition
from backend.modules.ontology.tabular_mapping.common import MappingValidation
from backend.modules.ontology.tabular_mapping.materialization import latest_relationship_rows
from backend.modules.ontology.tabular_mapping.materialization.keys import _row_key
from backend.modules.ontology.tabular_mapping.materialization.recovery_graph_source import (
    source_relationship_graph,
)
from backend.modules.ontology.tabular_mapping.materialization.recovery_source import (
    RecoveryReadLimit,
)
from backend.tests.integration.ontology.test_certified_identity_delta import _row, native_case  # noqa: F401

pytestmark = pytest.mark.integration


def _setup(session, native_case, *, cardinality):
    commit, _, mapping, table = native_case
    commit(
        "snapshot",
        [
            # Two snapshots of one observation date: the later row names EU.
            {**_row("one", "A", region="NA"), "observed_at": "2026-01-01"},
            {**_row("two", "A", region="EU"), "observed_at": "2026-01-01"},
            # Another date is its own interval and keeps its own target.
            {**_row("three", "A", region="NA"), "observed_at": "2026-01-03"},
        ],
    )
    session.add(
        RelationshipTypeDefinition(
            tenant_id=mapping.tenant_id,
            project_id=mapping.project_id,
            name="observed_in",
            display_name="Observed In",
            from_entity_type="account",
            to_entity_type="region",
            cardinality=cardinality,
            properties=[],
        )
    )
    target = SimpleNamespace(
        datatable_id=uuid.uuid4(),
        status="active",
        project_id=mapping.project_id,
        tenant_id=mapping.tenant_id,
        project_branch_id=mapping.project_branch_id,
    )
    rel = dict(
        relationship_type="observed_in",
        source_columns=["region"],
        target_identity_columns=["name"],
        target_datatable_id=str(target.datatable_id),
    )
    mapping.mapping_config = {
        **mapping.mapping_config,
        "row_filter": None,
        "aggregation": "time_series",
        "relationship_mappings": [rel],
        "time_series_properties": [{"timestamp_column": "observed_at"}],
    }
    session.add(mapping)
    session.commit()
    validation = MappingValidation(
        entity_type="account",
        identity_columns=["account_id"],
        name_column=None,
        property_mappings=[],
        relationship_mappings=[rel],
        aggregation="time_series",
        time_series_properties=[{"timestamp_column": "observed_at"}],
    )
    item = SimpleNamespace(
        relationship=rel,
        target_mapping=target,
        target_identity_types={"name": "TEXT"},
        join_targets=None,
    )
    return dict(
        mapping=mapping,
        table=table,
        validation=validation,
        resolved=[item],
        transaction_id=table.live_transaction_id,
        check_cancel=lambda: None,
        audit={},
        limits=RecoveryReadLimit(),
        scratch_bytes=4 * 1024 * 1024,
    )


def _pair(args, target):
    return dict(
        source={"row_key": _row_key(args["table"].id, {"account_id": "A"})},
        target={
            "row_key": _row_key(args["resolved"][0].target_mapping.datatable_id, {"name": target})
        },
        relationship_type="observed_in",
    )


def _day(day):
    return datetime(2026, 1, day, tzinfo=timezone.utc)


@pytest.mark.parametrize(
    ("cardinality", "expected"),
    [
        # Single-valued: 01-01 keeps only the later row's EU, 01-03 keeps NA.
        ("many_to_one", {"EU": (_day(1), _day(1)), "NA": (_day(3), _day(3))}),
        # Multi-valued: every row is a fact, so NA widens across both dates.
        ("many_to_many", {"EU": (_day(1), _day(1)), "NA": (_day(1), _day(3))}),
    ],
)
def test_source_graph_matches_materializer_single_valued_selection(
    db_session, native_case, monkeypatch, cardinality, expected
):
    monkeypatch.setattr(latest_relationship_rows, "_FREE_RESERVE_BYTES", 32 * 1024 * 1024)
    args = _setup(db_session, native_case, cardinality=cardinality)
    with source_relationship_graph(db_session, **args) as graph:
        assert graph.counts() == {"pairs": 2, "matched": 0, "unmatched": 2}
        actual = {target: graph.match_page([_pair(args, target)])[0] for target in sorted(expected)}
        assert actual == expected
        assert list(graph.remaining()) == []
