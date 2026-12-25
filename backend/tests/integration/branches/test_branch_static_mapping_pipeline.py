"""Branch mapping tests must not mutate Main's incremental read cursors."""

import pandas as pd
import pytest
from sqlmodel import select

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.knowledge.entities import Entity
from backend.models.project_branches import ProjectBranch
from backend.models.tables.read_cursors import CONSUMER_OBSERVATION_MAPPING, DataTableReadCursor
from backend.modules.managed_pipelines.apply_mapping_runtime import apply_tables
from backend.modules.managed_pipelines.service import ManagedPipelineValidationError
from backend.modules.managed_pipelines.table_cursors import advance
from backend.tests.api.admin.duckdb_query_layer_test_helpers import ingest
from backend.tests.integration.tabular.tabular_ontology_materialization_helpers import (
    _mapping,
    _seed_ontology,
)
from backend.tests.support.branch_worker import branch_worker_scope

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("require_resolved", [False, True])
def test_branch_static_mapping_replays_without_changing_main_cursor(
    db_session, project, require_resolved
):
    _seed_ontology(db_session, tenant_id=project.tenant_id, project_id=project.id,
                   entity_types=["basketball_team"])
    main = ingest(db_session, project, pd.DataFrame({"team_id": ["main"]}), "main_teams")
    main_mapping = _mapping(db_session, main, entity_type="basketball_team",
                            identity_columns=["team_id"], name_column="team_id")
    advance(db_session, datatable=main, consumer_kind=CONSUMER_OBSERVATION_MAPPING,
            consumer_id=main_mapping.id, transaction_id=main.live_transaction_id)
    branch = ProjectBranch(project_id=project.id, tenant_id=project.tenant_id, name="Test")
    db_session.add(branch)
    db_session.commit()
    main_cursor_id = db_session.exec(select(DataTableReadCursor.id)).one()
    main_transaction = db_session.get(DataTableReadCursor, main_cursor_id).transaction_id
    with selected_branch_scope(branch.id), branch_worker_scope(db_session):
        table = ingest(db_session, project, pd.DataFrame({"team_id": ["a", "b"]}), "branch_teams")
        _mapping(db_session, table, entity_type="basketball_team",
                 identity_columns=["team_id"], name_column="team_id")
        db_session.commit()
        for _ in range(2):
            result = apply_tables(db_session, project=project, tables=[table],
                                  actor_id=project.owner_id, require_resolved=require_resolved)
            db_session.commit()
            assert result.totals()["rows_applied"] == 2
            assert result.totals()["rows_failed"] == 0
        teams = db_session.exec(select(Entity).where(
            Entity.project_id == project.id, Entity.entity_type == "basketball_team"
        )).all()
        assert {x.canonical_name for x in teams} == {"a", "b"}
        assert db_session.exec(select(DataTableReadCursor.id)).all() == [main_cursor_id]
    db_session.expire_all()
    assert db_session.get(DataTableReadCursor, main_cursor_id).transaction_id == main_transaction


def test_branch_incremental_observations_fail_closed(db_session, project, monkeypatch):
    from types import SimpleNamespace

    from backend.modules.managed_pipelines import apply_mapping_runtime as runtime

    branch = ProjectBranch(project_id=project.id, tenant_id=project.tenant_id, name="Test")
    db_session.add(branch)
    db_session.commit()
    table = SimpleNamespace(display_name="source")
    mapping = SimpleNamespace(mapping_config={"observation_bindings": {"spatial": {}}})
    monkeypatch.setattr(runtime, "active_mapping", lambda *_: mapping)
    with selected_branch_scope(branch.id), pytest.raises(
        ManagedPipelineValidationError, match="only run on Main"
    ):
        apply_tables(db_session, project=project, tables=[table], actor_id=project.owner_id)
