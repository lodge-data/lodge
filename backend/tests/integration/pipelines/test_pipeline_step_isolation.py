"""A mapping step waits for an ontology build already in flight, and one step's
database error no longer poisons the session for the steps after it."""

from __future__ import annotations

import uuid

import pandas as pd
import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session

import backend.modules.managed_pipelines.apply_mapping_runtime as apply_mapping
import backend.modules.managed_pipelines.runs.execution as execution
import backend.modules.managed_pipelines.runs.node_transaction as node_transaction
from backend.models.projects.projects import Project
from backend.models.tables.tabular_ontology import TabularOntologyMaterializationRun
from backend.modules.ontology.tabular_mapping.service import create_manual_tabular_mapping
from backend.tests.api.admin.duckdb_query_layer_test_helpers import ingest

pytestmark = pytest.mark.integration


def _mapped_table(db_session: Session, project: Project):
    table = ingest(
        db_session,
        project,
        pd.DataFrame({"possession_key": ["g1-1", "g1-2"], "start_seconds": [1.0, 2.0]}),
        f"predictions_{uuid.uuid4().hex[:6]}",
    )
    mapping = create_manual_tabular_mapping(
        db_session,
        datatable=table,
        project_id=project.id,
        tenant_id=project.tenant_id,
        actor_id=None,
        mapping_config={
            "entity_type": "possession",
            "stratum": "operational",
            "identity_columns": ["possession_key"],
            "name_column": "possession_key",
            "property_mappings": [{"column": "start_seconds", "property": "start_seconds"}],
            "relationship_mappings": [],
        },
        title="possessions",
        proposed_by="test",
    )
    db_session.commit()
    return table, mapping


def test_a_queued_build_of_the_mapping_is_found_and_a_finished_one_is_not(
    db_session: Session, project: Project
) -> None:
    table, mapping = _mapped_table(db_session, project)
    assert apply_mapping._active_materialization_run(db_session, [table]) is None

    build = TabularOntologyMaterializationRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        mapping_id=mapping.id,
        schema_fingerprint="0" * 64,
        status="queued",
    )
    db_session.add(build)
    db_session.commit()
    found = apply_mapping._active_materialization_run(db_session, [table])
    assert found is not None and found.id == build.id

    build.status = "completed"
    db_session.add(build)
    db_session.commit()
    assert apply_mapping._active_materialization_run(db_session, [table]) is None


def test_a_failing_step_rolls_back_only_its_own_work(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    table, mapping = _mapped_table(db_session, project)

    def violate(session: Session, **_kwargs: object) -> None:
        # Two active builds of one mapping violate uq_tabular_ontology_runs_active_mapping.
        for _ in range(2):
            session.add(
                TabularOntologyMaterializationRun(
                    tenant_id=project.tenant_id,
                    project_id=project.id,
                    datatable_id=table.id,
                    mapping_id=mapping.id,
                    schema_fingerprint="0" * 64,
                    status="queued",
                )
            )
        session.flush()

    monkeypatch.setattr(node_transaction._node_dispatch, "_dispatch_ready_node", violate)
    with pytest.raises(IntegrityError):
        execution._dispatch_isolated(db_session)

    # The session is still usable for the next step, and the failed step left nothing.
    assert db_session.execute(text("SELECT 1")).scalar() == 1
    assert apply_mapping._active_materialization_run(db_session, [table]) is None


def test_a_step_that_commits_by_itself_keeps_its_work(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    table, mapping = _mapped_table(db_session, project)

    def commits(session: Session, **_kwargs: object) -> None:
        session.add(
            TabularOntologyMaterializationRun(
                tenant_id=project.tenant_id,
                project_id=project.id,
                datatable_id=table.id,
                mapping_id=mapping.id,
                schema_fingerprint="0" * 64,
                status="queued",
            )
        )
        session.commit()

    monkeypatch.setattr(node_transaction._node_dispatch, "_dispatch_ready_node", commits)
    execution._dispatch_isolated(db_session)
    db_session.rollback()
    assert apply_mapping._active_materialization_run(db_session, [table]) is not None


def test_a_build_queued_after_the_check_makes_the_step_wait_not_fail(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    from datetime import datetime, timezone
    from types import SimpleNamespace

    table, mapping = _mapped_table(db_session, project)
    racing = TabularOntologyMaterializationRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        mapping_id=mapping.id,
        schema_fingerprint="0" * 64,
        status="queued",
    )
    db_session.add(racing)
    db_session.commit()
    real_lookup = apply_mapping._active_materialization_run
    calls = {"n": 0}

    def lookup(session, tables):
        # The first check misses the build, as if it were queued a moment later.
        calls["n"] += 1
        return None if calls["n"] == 1 else real_lookup(session, tables)

    waited: list[object] = []
    monkeypatch.setattr(apply_mapping, "_active_materialization_run", lookup)
    monkeypatch.setattr(apply_mapping, "_input_tables", lambda *a, **k: [table])
    monkeypatch.setattr(
        apply_mapping, "_wait_for", lambda session, node, blocking, now: waited.append(blocking.id)
    )
    node = SimpleNamespace(status="pending", started_at=None)
    apply_mapping.dispatch_apply_mapping_node(
        db_session,
        project=project,
        definition_node=SimpleNamespace(config={}, dependencies=[]),  # type: ignore[arg-type]
        run_node=node,  # type: ignore[arg-type]
        run_nodes={},
        actor_id=None,
        now=datetime.now(timezone.utc),
    )
    assert waited == [racing.id]
    assert db_session.execute(text("SELECT 1")).scalar() == 1


@pytest.mark.parametrize(("failed", "unresolved", "unmapped", "message"), [
    (0, 1, False, "1 unresolved relationship"),
    (1, 0, False, "1 failed row"),
    (0, 0, True, "1 unmapped table"),
])
def test_required_relationship_targets_roll_back_the_mapping_step(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch,
    failed: int, unresolved: int, unmapped: bool, message: str,
) -> None:
    from datetime import datetime, timezone
    from types import SimpleNamespace

    from backend.modules.managed_pipelines.service import ManagedPipelineValidationError

    table, _mapping = _mapped_table(db_session, project)
    original_name = table.display_name
    monkeypatch.setattr(apply_mapping, "_input_tables", lambda *a, **k: [table])
    monkeypatch.setattr(apply_mapping, "_active_materialization_run", lambda *a, **k: None)

    def apply_with_unresolved(session, **kwargs):
        table.display_name = "temporary change"
        session.add(table)
        session.flush()
        return apply_mapping.MappingPass(
            applied=[apply_mapping.TableApplication(
                table=table, entity_type="possession", relationships_unresolved=unresolved,
                failed_rows=failed,
            )],
            unmapped=[table] if unmapped else [],
        )

    monkeypatch.setattr(apply_mapping, "apply_tables", apply_with_unresolved)
    node = SimpleNamespace(status="pending", started_at=None)
    with pytest.raises(ManagedPipelineValidationError, match=message):
        apply_mapping.dispatch_apply_mapping_node(
            db_session,
            project=project,
            definition_node=SimpleNamespace(
                config={"require_resolved_relationships": True}, dependencies=[]
            ),  # type: ignore[arg-type]
            run_node=node,  # type: ignore[arg-type]
            run_nodes={},
            actor_id=None,
            now=datetime.now(timezone.utc),
        )
    db_session.refresh(table)
    assert table.display_name == original_name
    assert db_session.execute(text("SELECT 1")).scalar() == 1


@pytest.mark.parametrize("partially_missing", [False, True])
def test_required_mapping_fails_if_input_tables_are_missing(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch,
    partially_missing: bool,
) -> None:
    from datetime import datetime, timezone
    from types import SimpleNamespace

    from backend.modules.managed_pipelines.service import ManagedPipelineValidationError

    table, _mapping = _mapped_table(db_session, project)
    monkeypatch.setattr(
        apply_mapping, "_input_tables", lambda *a, **k: [table] if partially_missing else []
    )
    config: dict[str, object] = {"require_resolved_relationships": True}
    if partially_missing:
        config["datatable_ids"] = [str(table.id), str(uuid.uuid4())]
    with pytest.raises(ManagedPipelineValidationError, match="input tables are missing"):
        apply_mapping.dispatch_apply_mapping_node(
            db_session, project=project,
            definition_node=SimpleNamespace(config=config, dependencies=[]),  # type: ignore[arg-type]
            run_node=SimpleNamespace(status="pending", started_at=None),  # type: ignore[arg-type]
            run_nodes={}, actor_id=None, now=datetime.now(timezone.utc),
        )


@pytest.mark.parametrize("already_known", [False, True])
def test_required_targets_reject_real_tabular_relationship_gaps(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch,
    already_known: bool,
) -> None:
    from datetime import datetime, timezone
    from types import SimpleNamespace

    from sqlmodel import col, select

    from backend.core.tables.transactions import commit_upsert
    from backend.models.knowledge.entities import Entity
    from backend.modules.managed_pipelines.service import ManagedPipelineValidationError
    from backend.modules.ontology.tabular_mapping.service import (
        materialize_tabular_ontology_mapping,
    )
    from backend.tests.integration.tabular.tabular_ontology_materialization_helpers import (
        _mapping,
        _seed_ontology,
    )
    from backend.tests.support.branch_worker import branch_worker_scope

    _seed_ontology(
        db_session, tenant_id=project.tenant_id, project_id=project.id,
        entity_types=["possession", "basketball_team"],
        relationship_types=[("offense_team", "possession", "basketball_team")],
    )
    teams = ingest(db_session, project, pd.DataFrame({"team_id": ["known"]}), "strict_teams")
    predictions = ingest(
        db_session, project,
        pd.DataFrame({
            "possession_key": ["one"], "team_id": ["known" if already_known else "missing"],
        }),
        "strict_predictions",
    )
    team_mapping = _mapping(
        db_session, teams, entity_type="basketball_team", identity_columns=["team_id"],
        name_column="team_id",
    )
    _mapping(
        db_session, predictions, entity_type="possession", identity_columns=["possession_key"],
        name_column="possession_key", relationship_mappings=[{
            "relationship_type": "offense_team", "source_columns": ["team_id"],
            "target_mapping_id": str(team_mapping.id), "target_identity_columns": ["team_id"],
            "target_entity_type": "basketball_team",
        }],
    )
    materialize_tabular_ontology_mapping(
        db_session, mapping=team_mapping, datatable=teams, tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    db_session.commit()
    if already_known:
        with branch_worker_scope(db_session):
            initial = apply_mapping.apply_tables(
                db_session, project=project, tables=[predictions],
                actor_id=project.owner_id, require_resolved=True,
            )
        assert initial.totals()["relationships_unresolved"] == 0
        db_session.commit()
        commit_upsert(
            db_session, datatable_id=predictions.id,
            df=pd.DataFrame({"possession_key": ["one"], "team_id": ["missing"]}),
            key_columns=["possession_key"], schema_snapshot=list(predictions.columns or []),
            idempotency_key=str(uuid.uuid4()),
        )
        db_session.commit()
        db_session.refresh(predictions)
    monkeypatch.setattr(apply_mapping, "_input_tables", lambda *a, **k: [predictions])
    monkeypatch.setattr(apply_mapping, "_active_materialization_run", lambda *a, **k: None)
    node = SimpleNamespace(status="pending", started_at=None)
    with branch_worker_scope(db_session), pytest.raises(
        ManagedPipelineValidationError, match="unresolved relationship"
    ):
        apply_mapping.dispatch_apply_mapping_node(
            db_session, project=project,
            definition_node=SimpleNamespace(
                config={"require_resolved_relationships": True}, dependencies=[]
            ),  # type: ignore[arg-type]
            run_node=node, run_nodes={}, actor_id=project.owner_id,  # type: ignore[arg-type]
            now=datetime.now(timezone.utc),
        )
    remaining = db_session.exec(select(Entity).where(
        col(Entity.project_id) == project.id, col(Entity.entity_type) == "possession"
    )).all()
    assert len(remaining) == int(already_known)
