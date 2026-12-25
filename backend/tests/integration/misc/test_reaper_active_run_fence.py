"""Maintenance must not retain an active worker's commit-fence row lock."""

import uuid

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.runtime import lock_run_for_commit
from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.models.tables.tabular_materialization_scratch import TabularMaterializationRunKey
from backend.models.tables.tabular_ontology import TabularMaterializationRunCursor
from backend.modules.ontology.projection.async_runs import RUN_KIND
from backend.modules.ontology.tabular_mapping.materialization.scratch_reclamation import (
    delete_terminal_scratch_batch,
)
from backend.tests.unit.tabular.test_tabular_materialization_run_lifecycle import _queued_run
from backend.tests.unit.tabular.test_tabular_materialization_run_lifecycle import dispatches as dispatches


@pytest.mark.parametrize("status", ["running", "stalled"])
def test_reaper_keeps_active_obsolete_generation_without_blocking_worker(
    engine, dispatches, status
):
    owner_id, project_id, token = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    with Session(engine) as setup:
        setup.add(User(id=owner_id, email=f"reaper-{owner_id}@test.local", display_name="Reaper"))
        setup.add(Project(id=project_id, name="Active reaper", owner_id=owner_id, tenant_id=None))
        setup.commit()
        run = _queued_run(setup, setup.get(Project, project_id))
        run.status, run.lease_token = status, token
        setup.add(run)
        setup.flush()
        setup.add(
            TabularMaterializationRunCursor(
                run_id=run.id,
                scratch_generation=uuid.uuid4(),
                stream_fingerprint="a" * 64,
                head_row_keys_checksum="b" * 64,
            )
        )
        setup.add(
            TabularMaterializationRunKey(
                run_id=run.id,
                generation=uuid.uuid4(),
                kind="entity_key",
                key="obsolete",
                is_new=False,
            )
        )
        setup.commit()
        run_id, mapping_id, table_id = run.id, run.mapping_id, run.datatable_id
    try:
        with Session(engine) as reaper, Session(engine) as worker:
            delete_terminal_scratch_batch(reaper, batch_size=10)
            # Keep the complete maintenance transaction open while a later
            # maintenance table/backlog probe is still running.
            worker.execute(text("SET LOCAL lock_timeout='100ms'"))
            lock_run_for_commit(worker, RUN_KIND, run_id, token)
            assert (
                reaper.execute(
                    text("SELECT count(*) FROM tabular_materialization_run_keys WHERE run_id=:run"),
                    {"run": run_id},
                ).scalar_one()
                == 1
            )
            worker.commit()
            reaper.commit()
        with Session(engine) as terminal:
            terminal.execute(
                text(
                    "UPDATE tabular_ontology_materialization_runs "
                    "SET status='failed',lease_token=NULL "
                    "WHERE id=:run"
                ),
                {"run": run_id},
            )
            terminal.commit()
            delete_terminal_scratch_batch(terminal, batch_size=10)
            assert (
                terminal.execute(
                    text("SELECT count(*) FROM tabular_materialization_run_keys WHERE run_id=:run"),
                    {"run": run_id},
                ).scalar_one()
                == 0
            )
            terminal.commit()
    finally:
        with Session(engine) as cleanup:
            cleanup.execute(
                text("DELETE FROM tabular_ontology_materialization_runs WHERE id=:run"),
                {"run": run_id},
            )
            cleanup.execute(
                text("DELETE FROM tabular_ontology_mappings WHERE id=:id"), {"id": mapping_id}
            )
            cleanup.execute(text("DELETE FROM data_tables WHERE id=:id"), {"id": table_id})
            cleanup.execute(text("DELETE FROM projects WHERE id=:id"), {"id": project_id})
            cleanup.execute(text("DELETE FROM users WHERE id=:id"), {"id": owner_id})
            cleanup.commit()
