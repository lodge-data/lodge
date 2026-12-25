"""phase_checkpoint must survive EVERY wrapper layer, proven on the real chain.

A phase-commit worker once died with ``unexpected keyword
argument 'phase_checkpoint'``: the kwarg was threaded through the runner and
core but dropped by the ``tabular_mapping.service`` forwarder in between —
and every worker test monkeypatched ``run_tabular_mapping_projection``, so
the real chain never executed with the kwarg.
These tests close that blind spot from both ends: a signature pin across
all four layers, and one real end-to-end materialization that counts the
checkpoint firing.
"""

from __future__ import annotations

import inspect

import pytest
from sqlmodel import Session, col, select

import backend.modules.ontology.tabular_mapping as tabular_mapping
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.models.tables.tabular_property_index import TabularOntologyPropertyIndexRun
from backend.modules.ontology.tabular_mapping import schema_fingerprint
from backend.tests.support.row_stream_helpers import fake_open_row_stream

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("native_scratch_for_small_tests")]


def test_phase_checkpoint_is_accepted_by_every_wrapper_layer() -> None:
    """A dropped kwarg at ANY forwarding layer is a prod TypeError."""
    from backend.modules.ontology.projection.runner import run_tabular_mapping_projection
    from backend.modules.ontology.tabular_mapping import service
    from backend.modules.ontology.tabular_mapping.materialization import core

    for layer in (
        run_tabular_mapping_projection,
        service.materialize_tabular_ontology_mapping,
        core._materialize_tabular_ontology_mapping_unit,
    ):
        assert "phase_checkpoint" in inspect.signature(layer).parameters, (
            f"{layer.__module__}.{layer.__qualname__} dropped phase_checkpoint"
        )


def test_phase_checkpoint_fires_through_the_real_chain(
    db_session: Session,
    project: Project,
) -> None:
    """End to end through the shim, service, and core — no monkeypatched runner."""
    db_session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="checkpoint_probe",
            display_name="Checkpoint Probe",
            properties=[],
        )
    )
    db_session.commit()
    table = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="CheckpointProbe",
        pg_table_name="test_checkpoint_probe",
        source_path="test://checkpoint-probe",
        source_filename="probe.csv",
        columns=[{"name": "probe_id", "type": "TEXT"}, {"name": "probe_name", "type": "TEXT"}],
        row_count=2,
    )
    db_session.add(table)
    db_session.commit()
    mapping = TabularOntologyMapping(
        tenant_id=table.tenant_id,
        project_id=table.project_id,
        datatable_id=table.id,
        version=1,
        status="active",
        name="Checkpoint Probe",
        schema_fingerprint=schema_fingerprint(table),
        mapping_config={
            "entity_type": "checkpoint_probe",
            "display_name": "Checkpoint Probe",
            "identity_columns": ["probe_id"],
            "name_column": "probe_name",
            "property_mappings": [],
            "relationship_mappings": [],
            "schema_fingerprint": schema_fingerprint(table),
            "aggregation": "row_per_entity",
        },
    )
    db_session.add(mapping)
    db_session.commit()

    checkpoint_calls: list[int] = []

    probe_rows = [
        {"probe_id": "p1", "probe_name": "Probe One"},
        {"probe_id": "p2", "probe_name": "Probe Two"},
    ]
    original_read_rows = tabular_mapping.open_row_stream
    tabular_mapping.open_row_stream = fake_open_row_stream(probe_rows)
    try:
        run = tabular_mapping.materialize_tabular_ontology_mapping(
            db_session,
            mapping=mapping,
            datatable=table,
            tenant_id=table.tenant_id,
            actor_id=project.owner_id,
            allow_stale_schema=True,
            phase_checkpoint=lambda: checkpoint_calls.append(1),
        )
    finally:
        tabular_mapping.open_row_stream = original_read_rows
    db_session.commit()

    assert run.status == "completed", getattr(run, "failures", None)
    # Preparation checkpoints persist intent; only the worker's successful
    # terminal fence may publish the child and its certified selection.
    assert checkpoint_calls
    assert run.execution_options["property_index_work_pending"]["rows_total"] == 2
    assert (
        db_session.exec(
            select(TabularOntologyPropertyIndexRun).where(
                col(TabularOntologyPropertyIndexRun.materialization_run_id) == run.id
            )
        ).all()
        == []
    )
