"""Recovery admission pins server-owned evidence and never queues a full rebuild."""

from copy import deepcopy

import pytest
from sqlalchemy import func
from sqlmodel import select

from backend.models.tables.tabular_ontology import (
    TabularMaterializationPreparationCursor,
    TabularMaterializationRunCursor,
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.modules.ontology.tabular_mapping.bounded_recovery_plan import (
    enqueue_bounded_recovery,
    resume_bounded_recovery,
)
from backend.tests.integration.tabular.test_timeseries_cache_reuse_publication import seeded_publication

pytestmark = pytest.mark.integration


def seed(session, project, monkeypatch):
    data, _ = seeded_publication(session, project, monkeypatch)
    mapping, table, checkpoint = data["mapping"], data["table"], data["run"]
    checkpoint.status = "failed"
    checkpoint.lease_token = None
    checkpoint.error = "original cache failure"
    previous = TabularOntologyMapping(
        datatable_id=table.id,
        project_id=project.id,
        tenant_id=project.tenant_id,
        version=mapping.version + 100,
        name="Retained definitions",
        schema_fingerprint=mapping.schema_fingerprint,
        mapping_config={
            **deepcopy(mapping.mapping_config),
            "time_series_properties": data["previous_properties"],
        },
    )
    preparation = TabularMaterializationPreparationCursor(
        run_id=checkpoint.id,
        aggregation="time_series",
        prepared_row_count=1,
        preparation_complete=True,
        stream_fingerprint="a" * 64,
        head_row_keys_checksum="b" * 64,
    )
    cursor = TabularMaterializationRunCursor(
        run_id=checkpoint.id,
        rows_committed=1,
        stream_fingerprint="c" * 64,
        head_row_keys_checksum="b" * 64,
    )
    session.add_all([checkpoint, previous, preparation, cursor])
    session.commit()
    args = dict(
        mapping=mapping,
        table=table,
        checkpoint_id=checkpoint.id,
        publication_id=data["publication"].id,
        previous_definition_mapping_id=previous.id,
        max_entities=1,
        max_index_changes=5,
    )
    return args, checkpoint, preparation


def test_admission_preserves_history_and_pins_recovery_inputs(db_session, project, monkeypatch):
    args, checkpoint, preparation = seed(db_session, project, monkeypatch)
    run = enqueue_bounded_recovery(db_session, **args)
    db_session.commit()
    assert run.id != checkpoint.id and run.status == "queued"
    plan = run.execution_options["bounded_recovery"]
    assert plan["checkpoint_run_id"] == str(checkpoint.id)
    assert plan["prepared_generation"] == str(preparation.generation)
    assert plan["source_transaction_id"] == str(args["table"].live_transaction_id)
    assert plan["property_index"] == {"max_entities": 1, "max_changes": 5}
    assert not run.execution_options.get("force_rebuild")
    assert checkpoint.status == "failed" and checkpoint.error == "original cache failure"
    assert run.row_count == 0 and run.entity_count == 0


@pytest.mark.parametrize(
    "damage",
    ["active", "partial", "budget", "source", "publication", "definitions", "prior_recovery"],
)
def test_admission_rejects_unproven_inputs_without_queuing(
    db_session, project, monkeypatch, damage
):
    args, checkpoint, preparation = seed(db_session, project, monkeypatch)
    if damage == "active":
        checkpoint.status = "running"
        db_session.add(checkpoint)
    elif damage == "partial":
        preparation.preparation_complete = False
        db_session.add(preparation)
    elif damage == "budget":
        args["max_entities"] = 0
    elif damage == "source":
        args["table"].live_transaction_id = None
        db_session.add(args["table"])
    elif damage == "publication":
        publication = db_session.get(TabularOntologyMaterializationRun, args["publication_id"])
        publication.status = "failed"
        db_session.add(publication)
    elif damage == "prior_recovery":
        checkpoint.execution_options = {"bounded_recovery": {"version": 1}}
        db_session.add(checkpoint)
    else:
        previous = db_session.get(TabularOntologyMapping, args["previous_definition_mapping_id"])
        config = deepcopy(previous.mapping_config)
        config["time_series_properties"][0]["value_column"] = "different"
        previous.mapping_config = config
        db_session.add(previous)
    db_session.commit()
    before = db_session.exec(
        select(func.count()).select_from(TabularOntologyMaterializationRun)
    ).one()
    with pytest.raises(ValueError):
        enqueue_bounded_recovery(db_session, **args)
    db_session.rollback()
    assert (
        db_session.exec(select(func.count()).select_from(TabularOntologyMaterializationRun)).one()
        == before
    )


def test_bounded_marker_cannot_fall_through_to_full_materialization(
    db_session, project, monkeypatch
):
    from backend.modules.ontology.projection import runner

    args, _, _ = seed(db_session, project, monkeypatch)
    run = enqueue_bounded_recovery(db_session, **args)

    def forbidden(*args, **kwargs):
        raise AssertionError("Full materialization must never run")

    monkeypatch.setattr(runner, "materialize_tabular_ontology_mapping", forbidden)
    with pytest.raises(ValueError, match="leased"):
        runner.run_tabular_mapping_projection(
            db_session,
            mapping=args["mapping"],
            datatable=args["table"],
            tenant_id=project.tenant_id,
            actor_id=None,
            trigger_kind="manual",
            existing_run=run,
        )


@pytest.mark.parametrize(
    "damage", ["completed", "lease", "mapping", "source", "budget", "indexing"]
)
def test_resume_rejects_changed_inputs_without_new_run(db_session, project, monkeypatch, damage):
    import uuid

    args, _, _ = seed(db_session, project, monkeypatch)
    run = enqueue_bounded_recovery(db_session, **args)
    run.status = "failed"
    plan = deepcopy(run.execution_options["bounded_recovery"])
    if damage == "completed":
        run.status = "completed"
    elif damage == "lease":
        run.lease_token = uuid.uuid4()
    elif damage == "mapping":
        args["mapping"].mapping_config = {
            **args["mapping"].mapping_config,
            "name_template": "changed",
        }
        db_session.add(args["mapping"])
    elif damage == "source":
        args["table"].live_transaction_id = None
        db_session.add(args["table"])
    elif damage == "budget":
        plan["property_index"]["max_changes"] = -1
    else:
        plan["property_index"]["progress"] = {"changes": 1}
    run.execution_options = {**run.execution_options, "bounded_recovery": plan}
    db_session.add(run)
    db_session.commit()
    count = db_session.exec(
        select(func.count()).select_from(TabularOntologyMaterializationRun)
    ).one()
    with pytest.raises(ValueError):
        resume_bounded_recovery(
            db_session, mapping=args["mapping"], table=args["table"], prior_run_id=run.id
        )
    assert (
        db_session.exec(select(func.count()).select_from(TabularOntologyMaterializationRun)).one()
        == count
    )
