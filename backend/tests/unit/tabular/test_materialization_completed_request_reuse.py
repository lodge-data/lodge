"""Completed request reuse separates worker observations from request semantics."""

import uuid
from datetime import datetime, timedelta, timezone

import pytest

from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.modules.ontology.projection.async_runs import (
    _run_matches_current_materialization_request,
)


@pytest.mark.parametrize(
    ("stored_extra", "requested_extra", "expected"),
    [
        ({"runtime_plan": {"pool_headroom": 4}}, {}, True),
        ({"live_stacks": {"at": "diagnostic-time", "stacks": {}}}, {}, True),
        (
            {
                "runtime_plan": {"pool_headroom": 4},
                "stage_timings": {"seconds": {"rows": 10}},
                "large_run_policy": {"large_run": True},
                "profile_consolidation_cursor": "last-entity",
            },
            {},
            True,
        ),
        ({"unknown_option": True}, {}, False),
        # The trigger names who asked; the same request writes the same output.
        ({"trigger_kind": "operator_recovery"}, {}, True),
        ({"materialization_context": {"retry_of": "prior-run"}}, {}, False),
        (
            {"relationship_dependency_fingerprint": "prior"},
            {"relationship_dependency_fingerprint": "current"},
            False,
        ),
        (
            {"runtime_plan": {}, "trigger_kind": "pipeline"},
            {"trigger_kind": "pipeline"},
            True,
        ),
        (
            {"runtime_plan": {}, "include_inferred_relationships": True},
            {"include_inferred_relationships": True},
            False,
        ),
    ],
)
def test_worker_runtime_observations_do_not_invalidate_completed_request(
    stored_extra: dict, requested_extra: dict, expected: bool
) -> None:
    changed_at = datetime(2026, 9, 1, tzinfo=timezone.utc)
    source_transaction = uuid.uuid4()
    mapping = TabularOntologyMapping(schema_fingerprint="schema", updated_at=changed_at)
    datatable = DataTable(live_transaction_id=source_transaction, updated_at=changed_at)
    run = TabularOntologyMaterializationRun(
        datatable_id=datatable.id,
        status="completed",
        failed_row_count=0,
        completed_at=changed_at + timedelta(seconds=1),
        source_transaction_id=source_transaction,
        schema_fingerprint="schema",
        execution_options={"include_inferred_relationships": False, **stored_extra},
    )

    assert (
        _run_matches_current_materialization_request(
            run,
            mapping=mapping,
            datatable=datatable,
            requested_options={"include_inferred_relationships": False, **requested_extra},
        )
        is expected
    )
