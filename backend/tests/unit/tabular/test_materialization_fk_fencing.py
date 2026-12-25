"""Run fences serialize lease changes without blocking child-ledger references."""

import uuid

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import OperationalError
from sqlmodel import Session

from backend.core.runtime import lock_run_for_commit
from backend.core.runtime.lease import RunLeaseLost
from backend.core.runtime.recovery import _candidate_rows
from backend.models.access.users import User
from backend.models.base import utcnow
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_materialization_scratch import TabularMaterializationRunKey
from backend.models.tables.tabular_ontology import (
    TabularMaterializationRunCursor,
    TabularOntologyMapping,
)
from backend.modules.ontology.projection.async_runs import RUN_KIND, enqueue_materialization_run
from backend.modules.ontology.tabular_mapping.materialization.scratch_reclamation import (
    _EligiblePairs,
    _reclaim_page,
)
from backend.tests.unit.tabular.test_tabular_materialization_run_lifecycle import _queued_run
from backend.tests.unit.tabular.test_tabular_materialization_run_lifecycle import dispatches as dispatches

pytestmark = pytest.mark.integration


@pytest.mark.parametrize(
    "lock_owner", ["commit_fence", "old_generation_reaper", "admission", "recovery"]
)
def test_run_fence_allows_child_fk_but_serializes_lease_revocation(
    engine: Engine, dispatches, lock_owner: str
) -> None:
    owner_id, project_id = uuid.uuid4(), uuid.uuid4()
    token, replacement = uuid.uuid4(), uuid.uuid4()
    with Session(engine) as setup:
        setup.add(User(id=owner_id, email=f"fk-fence-{owner_id}@test.local", display_name="Fence"))
        setup.add(Project(id=project_id, name="FK fence", owner_id=owner_id, tenant_id=None))
        setup.commit()
        project = setup.get(Project, project_id)
        assert project is not None
        run = _queued_run(setup, project)
        run.status = "queued" if lock_owner == "old_generation_reaper" else "running"
        run.lease_token = None if lock_owner == "old_generation_reaper" else token
        setup.add(run)
        setup.commit()
        run_id, mapping_id, datatable_id = run.id, run.mapping_id, run.datatable_id
        generation = uuid.uuid4()
        setup.add(
            TabularMaterializationRunCursor(
                run_id=run_id,
                scratch_generation=generation,
                stream_fingerprint="a" * 64,
                head_row_keys_checksum="b" * 64,
            )
        )
        setup.add(
            TabularMaterializationRunKey(
                run_id=run_id,
                generation=uuid.uuid4(),
                kind="relationship_id",
                key="old",
                is_new=False,
            )
        )
        setup.commit()

    try:
        with Session(engine) as fence, Session(engine) as child, Session(engine) as revoker:
            if lock_owner == "commit_fence":
                lock_run_for_commit(fence, RUN_KIND, run_id, token)
            elif lock_owner == "admission":
                mapping = fence.get(TabularOntologyMapping, mapping_id)
                table = fence.get(DataTable, datatable_id)
                assert mapping is not None and table is not None
                found = enqueue_materialization_run(
                    fence,
                    mapping=mapping,
                    datatable=table,
                    tenant_id=None,
                    actor_id=None,
                )
                assert found.id == run_id
            elif lock_owner == "recovery":
                candidates, _ = _candidate_rows(fence, RUN_KIND, utcnow(), limit=100)
                assert run_id in {candidate.id for candidate in candidates}
            else:
                keys = "tabular_materialization_run_keys"
                deleted = _reclaim_page(
                    fence, keys, _EligiblePairs(fence, keys), batch_size=100_000
                )
                assert deleted == 1
                assert (
                    fence.execute(
                        text(
                            "SELECT count(*) FROM tabular_materialization_run_keys "
                            "WHERE run_id=:run_id AND key='old'"
                        ),
                        {"run_id": run_id},
                    ).scalar_one()
                    == 0
                )
            child.execute(text("SET LOCAL lock_timeout = '500ms'"))
            child.execute(
                text("""
                INSERT INTO tabular_materialization_run_keys (run_id,generation,kind,key,is_new)
                VALUES (:run_id,:generation,'relationship_id','probe',false)
            """),
                {"run_id": run_id, "generation": generation},
            )
            child.commit()
            revoker.execute(text("SET LOCAL lock_timeout = '100ms'"))
            with pytest.raises(OperationalError, match="lock timeout"):
                revoker.execute(
                    text("""
                    UPDATE tabular_ontology_materialization_runs
                    SET lease_token=:token WHERE id=:run_id
                """),
                    {"token": replacement, "run_id": run_id},
                )
            revoker.rollback()
            fence.commit()
            revoker.execute(
                text("""
                UPDATE tabular_ontology_materialization_runs
                SET lease_token=:token WHERE id=:run_id
            """),
                {"token": replacement, "run_id": run_id},
            )
            revoker.commit()
            with pytest.raises(RunLeaseLost):
                lock_run_for_commit(fence, RUN_KIND, run_id, token)
    finally:
        with Session(engine) as cleanup:
            cleanup.execute(
                text("DELETE FROM tabular_ontology_materialization_runs WHERE id=:id"),
                {"id": run_id},
            )
            project = cleanup.get(Project, project_id)
            owner = cleanup.get(User, owner_id)
            if project is not None:
                cleanup.delete(project)
                cleanup.flush()
            if owner is not None:
                cleanup.delete(owner)
            cleanup.commit()
