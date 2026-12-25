"""A recorded mapping content fingerprint proves a prior output still matches.

``updated_at`` moves on a merge, a rename or an approval. A run that recorded
the mapping's content fingerprint stays reusable across such changes; a real
configuration change still fails closed; runs recorded before the fingerprint
existed keep the completion-freshness rule.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest

from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.modules.ontology.projection import materialization_baseline as baseline
from backend.modules.ontology.projection.async_runs import enqueue_materialization_run
from backend.modules.ontology.projection.materialization_semantics import (
    MAPPING_CONTENT_FINGERPRINT_OPTION as FINGERPRINT,
)
from backend.modules.ontology.projection.materialization_semantics import (
    mapping_content_fingerprint,
    output_inputs_changed,
)
from backend.tests.unit.tabular.test_materialization_baseline import _history
from backend.tests.unit.tabular.test_tabular_materialization_async_runs import _table_and_mapping


def _baseline(session, current, mapping, table):
    return baseline.certified_incremental_baseline(
        session, run=current, mapping=mapping, datatable=table
    )


@pytest.mark.parametrize(
    ("recorded", "change", "incremental"),
    [
        # Positive proof: only updated_at moved.
        (True, "touch", True),
        (True, "none", True),
        # A real configuration change fails closed, even when completion
        # freshness alone would have accepted the prior run.
        (True, "config", False),
        (True, "config_in_place", False),
        # Runs without a fingerprint behave exactly as before.
        (False, "touch", False),
        (False, "none", True),
        (False, "config_in_place", True),
    ],
)
def test_baseline_compares_recorded_mapping_content(
    db_session, project, recorded, change, incremental
):
    table, mapping, prior, current = _history(db_session, project)
    if recorded:
        prior.execution_options = {
            **prior.execution_options,
            FINGERPRINT: mapping_content_fingerprint(mapping),
        }
    if change in {"config", "config_in_place"}:
        mapping.mapping_config = {**mapping.mapping_config, "name_column": "changed"}
    if change in {"touch", "config"}:
        mapping.updated_at = prior.completed_at + timedelta(milliseconds=500)
    elif change == "config_in_place":
        # An edit that did not move updated_at past the prior completion.
        mapping.updated_at = prior.completed_at - timedelta(seconds=10)
    db_session.add_all([mapping, prior])
    db_session.commit()

    found = _baseline(db_session, current, mapping, table)

    assert (found is not None and found.id == prior.id) is incremental


def test_content_proof_keeps_every_other_guard(db_session, project):
    table, mapping, prior, current = _history(db_session, project)
    prior.execution_options = {
        **prior.execution_options,
        FINGERPRINT: mapping_content_fingerprint(mapping),
    }
    mapping.updated_at = prior.completed_at + timedelta(milliseconds=500)
    prior.schema_fingerprint = "old"
    db_session.add_all([mapping, prior])
    db_session.commit()

    assert _baseline(db_session, current, mapping, table) is None


def test_enqueue_records_the_mapping_fingerprint(db_session, project):
    table, mapping = _table_and_mapping(db_session, project)
    run = enqueue_materialization_run(
        db_session, mapping=mapping, datatable=table, tenant_id=project.tenant_id, actor_id=None
    )
    assert run.execution_options[FINGERPRINT] == mapping_content_fingerprint(mapping)
    # A derived record, not a requested option: runs with and without it compare equal.
    without = {k: v for k, v in run.execution_options.items() if k != FINGERPRINT}
    assert baseline.output_semantics(run.execution_options) == baseline.output_semantics(without)


@pytest.mark.parametrize(
    ("recorded", "touched", "current"),
    [(True, True, True), (True, False, True), (False, True, False), (False, False, True)],
)
def test_completed_request_reuse_uses_the_content_proof(recorded, touched, current):
    changed_at = datetime(2026, 9, 1, tzinfo=timezone.utc)
    source_transaction = uuid.uuid4()
    mapping = TabularOntologyMapping(
        schema_fingerprint="schema", updated_at=changed_at, mapping_config={"entity_type": "a"}
    )
    datatable = DataTable(live_transaction_id=source_transaction, updated_at=changed_at)
    options = {"include_inferred_relationships": False}
    if recorded:
        options[FINGERPRINT] = mapping_content_fingerprint(mapping)
    run = TabularOntologyMaterializationRun(
        datatable_id=datatable.id,
        status="completed",
        failed_row_count=0,
        completed_at=changed_at + timedelta(seconds=1),
        source_transaction_id=source_transaction,
        schema_fingerprint="schema",
        execution_options=options,
    )
    if touched:
        mapping.updated_at = changed_at + timedelta(seconds=2)

    assert (
        baseline.run_matches_current_materialization_request(
            run,
            mapping=mapping,
            datatable=datatable,
            requested_options={"include_inferred_relationships": False},
        )
        is current
    )


def test_pipeline_mapping_hash_is_not_an_output_input():
    """The pipeline's own mapping hash includes updated_at; content is proven separately."""

    def options(mapping_hash: str) -> dict:
        return {
            "trigger_kind": "pipeline",
            "materialization_context": {
                "producer_kind": "managed_pipeline",
                "pipeline_ontology_mapping_fingerprint": mapping_hash,
                "managed_pipeline_node_key": "node",
            },
        }

    assert baseline.output_semantics(options("before")) == baseline.output_semantics(
        options("after")
    )
    # Pipeline evidence matching still sees it.
    assert baseline.semantic_materialization_options(
        options("before")
    ) != baseline.semantic_materialization_options(options("after"))


@pytest.mark.parametrize(
    ("previous", "current", "changed"),
    [
        ({"a": 1}, {"a": 1, FINGERPRINT: "x"}, False),
        ({"a": 1, FINGERPRINT: "x"}, {"a": 1, FINGERPRINT: "x"}, False),
        ({"a": 1, FINGERPRINT: "x"}, {"a": 1, FINGERPRINT: "y"}, True),
        ({"a": 1}, {"a": 2, FINGERPRINT: "x"}, True),
    ],
)
def test_claim_replays_a_prefix_only_when_output_inputs_changed(previous, current, changed):
    assert output_inputs_changed(previous, current) is changed


@pytest.mark.parametrize("edit", ["legacy_run", "config_changed"])
def test_claim_keeps_a_committed_prefix_unless_mapping_content_changed(db_session, project, edit):
    from backend.core.runtime import Claimed
    from backend.models.tables.tabular_ontology import TabularMaterializationRunCursor
    from backend.modules.ontology.projection.async_runs import claim_materialization_run
    from backend.tests.unit.tabular.test_tabular_materialization_run_lifecycle import _queued_run

    run = _queued_run(db_session, project)
    mapping = db_session.get(TabularOntologyMapping, run.mapping_id)
    if edit == "legacy_run":
        # Queued before fingerprints existed: stamping one is not a change.
        run.execution_options = {k: v for k, v in run.execution_options.items() if k != FINGERPRINT}
        db_session.add(run)
    else:
        mapping.mapping_config = {**mapping.mapping_config, "name_column": "changed"}
        db_session.add(mapping)
    cursor = TabularMaterializationRunCursor(
        run_id=run.id,
        rows_committed=1,
        batch_seq=1,
        stream_fingerprint="prefix",
        head_row_keys_checksum="prefix",
        scratch_generation=uuid.uuid4(),
    )
    db_session.add(cursor)
    db_session.commit()

    assert isinstance(claim_materialization_run(db_session, run_id=run.id), Claimed)
    db_session.commit()
    db_session.refresh(run)
    db_session.refresh(cursor)

    assert run.execution_options[FINGERPRINT] == mapping_content_fingerprint(mapping)
    assert cursor.stream_fingerprint == ("prefix" if edit == "legacy_run" else "")


@pytest.mark.parametrize(
    ("recorded", "change", "reused"),
    [(True, "touch", True), (True, "config", False), (False, "touch", False)],
)
def test_entity_reuse_compares_recorded_mapping_content(
    db_session, project, recorded, change, reused
):
    from backend.modules.ontology.tabular_mapping.materialization import entity_reuse

    table, mapping, prior, current = _history(db_session, project)
    # Same source: the entity certificate, not the incremental baseline.
    current.source_transaction_id = prior.source_transaction_id
    table.live_transaction_id = prior.source_transaction_id
    if recorded:
        prior.execution_options = {
            **prior.execution_options,
            FINGERPRINT: mapping_content_fingerprint(mapping),
        }
    if change == "config":
        mapping.mapping_config = {**mapping.mapping_config, "name_column": "changed"}
    mapping.updated_at = prior.completed_at + timedelta(milliseconds=500)
    db_session.add_all([prior, current, table, mapping])
    db_session.commit()

    found = entity_reuse.certified_entity_baseline(
        db_session, run=current, mapping=mapping, datatable=table
    )

    assert (found is not None) is reused
