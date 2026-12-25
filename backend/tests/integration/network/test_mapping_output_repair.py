"""Real database repair, interruption, restoration, and source isolation."""

import uuid
from copy import deepcopy
from datetime import timedelta

import pytest
from sqlmodel import select

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.base import utcnow
from backend.models.knowledge.tabular_relationship_bundles import (
    TabularRelationshipBundle as Bundle,
)
from backend.models.tables.tabular_output_repair import TabularOutputRepairBackup as Backup
from backend.modules.ontology.projection import runner
from backend.modules.ontology.projection.materialization_baseline import mapping_unchanged_since
from backend.modules.ontology.projection.materialization_semantics import (
    stamp_relationship_semantics,
)
from backend.modules.ontology.tabular_mapping.materialization.terminal_state import (
    MaterializationTerminalState,
)
from backend.modules.ontology.tabular_mapping.output_repair_plan import (
    enqueue_repair,
    preview_repair,
)
from tests.integration.tabular.test_timeseries_cache_completion import parent_fixture

pytestmark = pytest.mark.integration


def prepare(session, project, monkeypatch, count=1, first_bounds=None):
    table, source, mapping, ref, parent = parent_fixture(session, project, monkeypatch)
    mapping.mapping_config = {
        **mapping.mapping_config,
        "relationship_mappings": [
            {
                "relationship_type": "associated",
                **(
                    first_bounds
                    or {"valid_from_column": "played_at", "valid_to_column": "played_at"}
                ),
            },
            {
                "relationship_type": "played",
                "valid_from_column": "played_at",
                "valid_to_column": "played_at",
            },
        ],
    }
    mapping.updated_at = utcnow()
    parent.completed_at = utcnow() + timedelta(seconds=1)
    parent.execution_options = stamp_relationship_semantics(parent.execution_options, mapping)
    session.add_all([mapping, parent])
    rows = []
    for i in range(count):
        rows.append(
            Bundle(
                branch_scope_id=uuid.UUID(int=0),
                bundle_id=uuid.UUID(int=i + 1),
                created_at=utcnow(),
                updated_at=utcnow(),
                tenant_id=mapping.tenant_id,
                project_id=project.id,
                mapping_id=mapping.id,
                source_entity_id=uuid.uuid4(),
                row_key=str(i),
                chunk_ordinal=0,
                relationship_ids=[uuid.uuid4(), uuid.uuid4()],
                target_entity_ids=[uuid.uuid4(), uuid.uuid4()],
                evidence_ids=[uuid.uuid4(), uuid.uuid4()],
                mapping_ordinals=[0, 1],
                valid_from_values=[utcnow(), utcnow()],
                valid_to_values=[utcnow() + timedelta(days=1), utcnow() + timedelta(days=4)],
            )
        )
    session.add_all(rows)
    session.commit()

    def forbidden(*args, **kwargs):
        pytest.fail("A date repair must never extract entities or regenerate properties")

    monkeypatch.setattr(runner, "materialize_tabular_ontology_mapping", forbidden)
    return table, mapping, rows


def queue(session, table, mapping, **kwargs):
    if not kwargs:
        plan, token = preview_repair(session, mapping=mapping, table=table, ordinals=[0])
        assert plan["relationships"] == plan["bundles"]
        kwargs = {"ordinals": [0], "token": token}
    run = enqueue_repair(session, mapping=mapping, table=table, actor_id=None, **kwargs)
    session.commit()
    return run


def execute(session, table, mapping, run, checkpoint=None):
    terminal = MaterializationTerminalState()
    runner.run_tabular_mapping_projection(
        session,
        mapping=mapping,
        datatable=table,
        tenant_id=mapping.tenant_id,
        actor_id=None,
        trigger_kind="manual",
        existing_run=run,
        phase_checkpoint=checkpoint or session.commit,
        deferred_terminal_state=terminal,
    )
    assert terminal.require() == ("completed", None)
    run.status = "completed"
    run.completed_at = utcnow() + timedelta(seconds=1)
    session.add(run)
    session.commit()


def test_dates_repair_and_restore_preserve_other_relationships(db_session, project, monkeypatch):
    table, mapping, rows = prepare(db_session, project, monkeypatch)
    db_session.refresh(rows[0])
    before = deepcopy(rows[0].model_dump())
    config = deepcopy(mapping.mapping_config)
    run = queue(db_session, table, mapping)
    execute(db_session, table, mapping, run)
    db_session.refresh(rows[0])
    assert rows[0].valid_from_values == [None, before["valid_from_values"][1]]
    assert rows[0].valid_to_values == [None, before["valid_to_values"][1]]
    for key in ("relationship_ids", "evidence_ids", "target_entity_ids", "source_entity_id"):
        assert getattr(rows[0], key) == before[key]
    assert mapping.mapping_config["relationship_mappings"][0]["valid_time_mode"] == "undated"
    # The repaired output is certified against the configuration it wrote.
    assert mapping_unchanged_since(run, mapping)
    assert db_session.exec(select(Backup)).one().before["valid_from_values"][0]
    undo = queue(db_session, table, mapping, undo_run_id=run.id)
    execute(db_session, table, mapping, undo)
    db_session.refresh(rows[0])
    assert rows[0].valid_from_values == before["valid_from_values"]
    assert rows[0].valid_to_values == before["valid_to_values"]
    assert mapping.mapping_config == config


def test_dates_repair_clears_fixed_mapping_dates(db_session, project, monkeypatch):
    """Marking dates unknown must not leave a fixed date to stamp the next run."""
    table, mapping, rows = prepare(
        db_session,
        project,
        monkeypatch,
        first_bounds={"valid_from_date": "2025-08-01", "valid_to_column": "played_at"},
    )
    run = queue(db_session, table, mapping)
    execute(db_session, table, mapping, run)
    db_session.refresh(rows[0])
    assert rows[0].valid_from_values[0] is None
    repaired = mapping.mapping_config["relationship_mappings"][0]
    assert repaired["valid_time_mode"] == "undated"
    assert not {"valid_from_date", "valid_to_column"} & set(repaired)


def test_interrupted_repair_resumes_committed_bundles(db_session, project, monkeypatch):
    from backend.modules.ontology.tabular_mapping import output_repair_worker

    monkeypatch.setattr(output_repair_worker, "PAGE_SIZE", 2)
    table, mapping, rows = prepare(db_session, project, monkeypatch, count=3)
    run = queue(db_session, table, mapping)
    calls = 0

    def checkpoint():
        nonlocal calls
        db_session.commit()
        calls += 1
        if calls == 2:
            raise InterruptedError("cancelled after committed page")

    with pytest.raises(InterruptedError):
        execute(db_session, table, mapping, run, checkpoint)
    db_session.rollback()
    run.status = "cancelled"
    db_session.add(run)
    db_session.commit()
    assert len(db_session.exec(select(Backup)).all()) == 2
    resumed = queue(db_session, table, mapping, resume_run_id=run.id)
    execute(db_session, table, mapping, resumed)
    assert len(db_session.exec(select(Backup)).all()) == 3
    for row in rows:
        db_session.refresh(row)
        assert row.valid_from_values[0] is None


@pytest.mark.parametrize("change", ["source", "config", "output", "branch"])
def test_preview_cannot_apply_after_inputs_change(db_session, project, monkeypatch, change):
    table, mapping, rows = prepare(db_session, project, monkeypatch)
    _, token = preview_repair(db_session, mapping=mapping, table=table, ordinals=[0])
    if change == "source":
        table.live_transaction_id = None
        db_session.add(table)
    elif change == "config":
        mapping.mapping_config = {**mapping.mapping_config, "display_name": "changed"}
        db_session.add(mapping)
    elif change == "output":
        rows[0].updated_at = utcnow()
        db_session.add(rows[0])
    db_session.commit()
    with selected_branch_scope(uuid.uuid4() if change == "branch" else None):
        with pytest.raises(ValueError):
            queue(db_session, table, mapping, ordinals=[0], token=token)


def test_restore_refuses_overwriting_changed_relationship(db_session, project, monkeypatch):
    table, mapping, rows = prepare(db_session, project, monkeypatch)
    run = queue(db_session, table, mapping)
    execute(db_session, table, mapping, run)
    rows[0].valid_from_values = [utcnow(), rows[0].valid_from_values[1]]
    db_session.add(rows[0])
    db_session.commit()
    undo = queue(db_session, table, mapping, undo_run_id=run.id)
    with pytest.raises(ValueError, match="cannot overwrite"):
        execute(db_session, table, mapping, undo)


def test_undated_policy_bypasses_source_update_dates_in_both_engines():
    from backend.modules.ontology.tabular_mapping.materialization.native_relationship_sql import (
        relationship_interval,
    )
    from backend.modules.ontology.tabular_mapping.valid_time import relationship_valid_interval

    rel = {"valid_time_mode": "undated"}
    assert relationship_valid_interval(rel, {"updateddate": "2020-02-08"}, idx_label="rel") == (
        None,
        None,
    )
    assert relationship_interval(None, None, rel) == (
        "NULL::TIMESTAMPTZ",
        "NULL::TIMESTAMPTZ",
        "false",
    )


def test_restore_refuses_overwriting_changed_mapping(db_session, project, monkeypatch):
    table, mapping, _ = prepare(db_session, project, monkeypatch)
    run = queue(db_session, table, mapping)
    execute(db_session, table, mapping, run)
    mapping.mapping_config = {**mapping.mapping_config, "display_name": "new setting"}
    db_session.add(mapping)
    db_session.commit()
    with pytest.raises(ValueError, match="cannot overwrite"):
        queue(db_session, table, mapping, undo_run_id=run.id)


def test_worker_rejects_wrong_project_before_writing(db_session, project, monkeypatch):
    table, mapping, _ = prepare(db_session, project, monkeypatch)
    run = queue(db_session, table, mapping)
    with db_session.no_autoflush:
        run.project_id = uuid.uuid4()
        with pytest.raises(ValueError, match="outside the mapping scope"):
            execute(db_session, table, mapping, run)
    db_session.rollback()
    assert not db_session.exec(select(Backup)).all()


@pytest.mark.parametrize("status", ["failed", "cancelled"])
def test_cache_repair_resumes_without_full_materialization(
    db_session, project, monkeypatch, status
):
    from backend.modules.ontology.projection.async_runs import enqueue_materialization_run
    from backend.modules.ontology.tabular_mapping.materialization.cache_repair import (
        CACHE_REPAIR_PARENT,
    )

    table, _, mapping, _, parent = parent_fixture(db_session, project, monkeypatch)
    first = enqueue_materialization_run(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=None,
        cache_repair_only=True,
    )
    first.status = status
    db_session.add(first)
    db_session.commit()
    second = enqueue_materialization_run(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=None,
        cache_repair_only=True,
    )
    assert second.id != first.id
    assert second.execution_options[CACHE_REPAIR_PARENT] == str(parent.id)
    second.status = status
    table.live_transaction_id = None
    db_session.add_all([second, table])
    db_session.commit()
    with pytest.raises(ValueError, match="unchanged"):
        enqueue_materialization_run(
            db_session,
            mapping=mapping,
            datatable=table,
            tenant_id=project.tenant_id,
            actor_id=None,
            cache_repair_only=True,
        )


def test_future_materialization_keeps_unknown_dates_undated(db_session, project):
    from tests.unit.ontology.test_relationship_valid_time import (
        _mapping_for_table,
        _materialize,
        _seed_roster_world,
        _table_by_name,
    )

    _seed_roster_world(db_session, project)
    table = _table_by_name(db_session, project, "Players")
    mapping = _mapping_for_table(db_session, table)
    config = deepcopy(mapping.mapping_config)
    for rel in config["relationship_mappings"]:
        rel.pop("valid_from_column", None)
        rel.pop("valid_to_column", None)
        rel["valid_time_mode"] = "undated"
    mapping.mapping_config = config
    db_session.add(mapping)
    db_session.commit()
    _materialize(
        db_session,
        mapping=mapping,
        table=table,
        rows=[
            {"player_id": "p1", "player_name": "Player", "team_id": "t1", "season": "2021"},
            {"player_id": "p1", "player_name": "Player", "team_id": "t1", "season": "2022"},
        ],
    )
    from backend.models.knowledge.entities import EntityRelationship

    edges = db_session.exec(
        select(EntityRelationship).where(EntityRelationship.project_id == project.id)
    ).all()
    bundles = db_session.exec(select(Bundle).where(Bundle.mapping_id == mapping.id)).all()
    assert edges or bundles
    assert all(edge.valid_from is None and edge.valid_to is None for edge in edges)
    assert all(all(v is None for v in b.valid_from_values + b.valid_to_values) for b in bundles)
