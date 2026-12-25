"""A snapshot mapping cannot silently transfer existing record identities."""

from datetime import datetime, timezone
from types import SimpleNamespace

import pandas as pd
import pytest
from sqlmodel import col, select

from backend.models.knowledge.entities import Entity
from backend.models.tables.read_cursors import DataTableReadCursor
from backend.modules.managed_pipelines import apply_mapping_runtime as runtime
from backend.modules.managed_pipelines.identity_guard import guard_identity_snapshot
from backend.modules.managed_pipelines.service import ManagedPipelineValidationError
from backend.tests.api.admin.duckdb_query_layer_test_helpers import ingest
from backend.tests.integration.tabular.tabular_ontology_materialization_helpers import (
    _mapping,
    _seed_ontology,
)
from backend.tests.support.branch_worker import branch_worker_scope

pytestmark = pytest.mark.integration
GUARD = {
    "group_column": "group_id",
    "identity_column": "record_id",
    "compare_columns": ["clock", "team"],
}


def seed(db_session, project):
    _seed_ontology(
        db_session, tenant_id=project.tenant_id, project_id=project.id, entity_types=["play"]
    )
    rows = [
        {"group_id": "game", "record_id": "a", "clock": "10:00", "team": "home"},
        {"group_id": "game", "record_id": "b", "clock": "09:50", "team": "away"},
    ]
    table = ingest(db_session, project, pd.DataFrame(rows), "plays")
    mapping = _mapping(
        db_session,
        table,
        entity_type="play",
        identity_columns=["record_id"],
        name_column="record_id",
        property_mappings=[
            {"column": f, "property": f, "type": "string"}
            for f in ("group_id", "record_id", "clock", "team")
        ],
    )
    for row in rows:
        db_session.add(
            Entity(
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_type="play",
                canonical_name=row["record_id"],
                properties=row,
            )
        )
    db_session.commit()
    return table, mapping, rows


def test_same_snapshot_and_a_new_group_are_allowed(db_session, project):
    _, mapping, rows = seed(db_session, project)
    with branch_worker_scope(db_session):
        guard_identity_snapshot(
            db_session, project=project, mapping=mapping, rows=rows, config=GUARD
        )
        fresh = [{"group_id": "new game", "record_id": "c", "clock": "10:00", "team": "home"}]
        guard_identity_snapshot(
            db_session, project=project, mapping=mapping, rows=fresh, config=GUARD
        )


@pytest.mark.parametrize(
    "change",
    ["missing", "new", "swapped", "duplicate", "missing_evidence", "nonfinite", "numeric_id"],
)
def test_changed_or_ambiguous_snapshot_is_refused(db_session, project, change):
    _, mapping, rows = seed(db_session, project)
    if change == "missing":
        rows.pop()
    if change == "new":
        rows[1]["record_id"] = "c"
    if change == "swapped":
        rows[0]["team"], rows[1]["team"] = rows[1]["team"], rows[0]["team"]
    if change == "duplicate":
        rows[1]["record_id"] = "a"
    if change == "missing_evidence":
        rows[0]["clock"] = None
    if change == "nonfinite":
        rows[0]["clock"] = float("nan")
    if change == "numeric_id":
        rows[0]["record_id"] = 12
    with (
        branch_worker_scope(db_session),
        pytest.raises(ManagedPipelineValidationError, match="identit"),
    ):
        guard_identity_snapshot(
            db_session, project=project, mapping=mapping, rows=rows, config=GUARD
        )


def test_pipeline_dispatch_refuses_changed_identity_before_mapping(
    db_session, project, monkeypatch
):
    import uuid

    from backend.models.pipelines.runs import ManagedPipelineRunNode

    table, _, _ = seed(db_session, project)
    entity = db_session.exec(
        select(Entity).where(
            col(Entity.project_id) == project.id, col(Entity.canonical_name) == "a"
        )
    ).one()
    entity.properties = {**entity.properties, "team": "different", "review": "preserve"}
    db_session.add(entity)
    db_session.commit()
    monkeypatch.setattr(runtime, "_input_tables", lambda *args: [table])
    monkeypatch.setattr(runtime, "_active_materialization_run", lambda *args: None)
    monkeypatch.setattr(
        runtime._run_state,
        "mark_node_succeeded",
        lambda *args, **kwargs: pytest.fail("Mismatched identities reached successful mapping"),
    )
    node = ManagedPipelineRunNode(
        tenant_id=project.tenant_id,
        project_id=project.id,
        run_id=uuid.uuid4(),
        definition_id=uuid.uuid4(),
        node_key="map",
        node_type="datatable_materialization",
    )
    with (
        branch_worker_scope(db_session),
        pytest.raises(ManagedPipelineValidationError, match="evidence changed"),
    ):
        runtime.dispatch_apply_mapping_node(
            db_session,
            project=project,
            definition_node=SimpleNamespace(config={"identity_guard": GUARD}, dependencies=[]),
            run_node=node,
            run_nodes={},
            actor_id=project.owner_id,
            now=datetime.now(timezone.utc),
        )
    db_session.expire_all()
    assert db_session.get(Entity, entity.id).properties["review"] == "preserve"
    assert not db_session.exec(select(DataTableReadCursor)).all()


def test_prediction_handoff_checks_identity_before_replacing_a_mapping(
    db_session, project, monkeypatch
):
    import uuid

    from backend.models.pipelines.runs import ManagedPipelineRunNode
    from backend.modules.managed_pipelines import model_runtime

    table, mapping, _ = seed(db_session, project)
    entity = db_session.exec(
        select(Entity).where(
            col(Entity.project_id) == project.id, col(Entity.canonical_name) == "a"
        )
    ).one()
    entity.properties = {**entity.properties, "team": "different", "review": "preserve"}
    db_session.add(entity)
    db_session.commit()
    run = SimpleNamespace(
        id=uuid.uuid4(),
        project_id=project.id,
        output_datatable_id=table.id,
        status="succeeded",
        phase="complete",
        progress={},
        reserved_cost_microusd=0,
        accrued_cost_microusd=0,
        provider_state={"prediction_transaction_id": str(table.live_transaction_id)},
    )
    node = ManagedPipelineRunNode(
        tenant_id=project.tenant_id,
        project_id=project.id,
        run_id=uuid.uuid4(),
        definition_id=uuid.uuid4(),
        node_key="predict",
        node_type="model_predict",
        output_assets=[
            {
                "asset_kind": "model_run",
                "asset_id": str(run.id),
                "output_mapping_template_id": str(mapping.id),
                "identity_guard": GUARD,
            }
        ],
    )
    monkeypatch.setattr(model_runtime, "_model_run", lambda *_: run)
    monkeypatch.setattr(
        model_runtime,
        "ensure_prediction_mapping",
        lambda *args, **kwargs: pytest.fail(
            "A mismatched mapping must not replace its predecessor"
        ),
    )
    with branch_worker_scope(db_session):
        assert model_runtime.reconcile_model_predict_node(
            db_session, node, datetime.now(timezone.utc)
        )
        # This probe uses a transient node, without persisted run/definition parents.
        db_session.expunge(node)
    assert node.status == "failed"
    assert "identity evidence changed" in node.error_samples[0]["message"]
    assert entity.properties["review"] == "preserve"


def test_group_lock_blocks_a_concurrent_guarded_write(db_session, project, engine):
    from sqlalchemy import text
    from sqlmodel import Session

    from backend.modules.managed_pipelines.identity_guard import _group_lock_key

    _, mapping, rows = seed(db_session, project)
    with branch_worker_scope(db_session):
        guard_identity_snapshot(
            db_session, project=project, mapping=mapping, rows=rows, config=GUARD
        )
        with Session(engine) as competing:
            locked = competing.scalar(
                text("SELECT pg_try_advisory_xact_lock(:key)"),
                {"key": _group_lock_key(project, "play", "group_id", "game")},
            )
            assert locked is False


def test_guard_does_not_consider_another_projects_records(db_session, project):
    import uuid

    from backend.models.projects.projects import Project

    _, mapping, _ = seed(db_session, project)
    other = Project(
        id=uuid.uuid4(), tenant_id=project.tenant_id, name="other", owner_id=project.owner_id
    )
    db_session.add(other)
    db_session.flush()
    db_session.add(
        Entity(
            tenant_id=project.tenant_id,
            project_id=other.id,
            entity_type="play",
            canonical_name="other",
            properties={"group_id": "new", "record_id": "wrong"},
        )
    )
    db_session.commit()
    new = [{"group_id": "new", "record_id": "right", "clock": "10:00", "team": "home"}]
    with branch_worker_scope(db_session):
        guard_identity_snapshot(
            db_session, project=project, mapping=mapping, rows=new, config=GUARD
        )


def test_guard_refuses_a_partially_visible_project(db_session, project):
    from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
    from backend.core.middleware.tenant_context import tenant_scope
    from backend.tests.support.guest_access import define_dimension, restrict_entity

    _, mapping, rows = seed(db_session, project)
    entity = db_session.exec(
        select(Entity).where(
            col(Entity.project_id) == project.id, col(Entity.canonical_name) == "a"
        )
    ).one()
    with (
        tenant_scope(project.tenant_id),
        principal_scope(AccessPrincipal("user", str(project.owner_id))),
    ):
        defined = define_dimension(db_session, project, "identity-review", ["restricted"])
        restrict_entity(db_session, defined, entity.id, "restricted")
        db_session.commit()
        with pytest.raises(ManagedPipelineValidationError, match="every existing record"):
            guard_identity_snapshot(
                db_session, project=project, mapping=mapping, rows=rows, config=GUARD
            )


def test_table_guard_refuses_hidden_existing_records(db_session, project):
    from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
    from backend.core.middleware.tenant_context import tenant_scope
    from backend.modules.managed_pipelines.identity_guard import guard_identity_table
    from backend.tests.support.guest_access import define_dimension, restrict_entity

    table, mapping, _ = seed(db_session, project)
    entity = db_session.exec(
        select(Entity).where(
            col(Entity.project_id) == project.id, col(Entity.canonical_name) == "a"
        )
    ).one()
    with (
        tenant_scope(project.tenant_id),
        principal_scope(AccessPrincipal("user", str(project.owner_id))),
    ):
        defined = define_dimension(db_session, project, "identity-table-review", ["restricted"])
        restrict_entity(db_session, defined, entity.id, "restricted")
        db_session.commit()
        with pytest.raises(ManagedPipelineValidationError, match="every existing record"):
            guard_identity_table(
                db_session, project=project, mapping=mapping, table=table, config=GUARD
            )


def test_guard_reads_a_cleared_protected_group_property(db_session, project):
    import uuid

    from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
    from backend.core.middleware.tenant_context import tenant_scope
    from backend.modules.assets import AssetKind
    from backend.modules.permissions.data_access.property_values import set_rule_properties
    from backend.modules.permissions.data_access.store import replace_principal_grants
    from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
    from backend.tests.support.guest_access import define_dimension, owner_role

    _, mapping, rows = seed(db_session, project)
    entity = db_session.exec(
        select(Entity).where(
            col(Entity.project_id) == project.id, col(Entity.canonical_name) == "a"
        )
    ).one()
    actor = AccessPrincipal("user", str(project.owner_id))
    with tenant_scope(project.tenant_id), principal_scope(actor):
        defined = define_dimension(db_session, project, "identity-field", ["allowed"])
        floor = AccessRequirements(
            frozenset({ScopeRequirement(defined.dimension, frozenset({defined.keys["allowed"]}))})
        )
        with owner_role(db_session):
            set_rule_properties(
                db_session,
                project.id,
                AssetKind.ENTITY,
                entity.id,
                uuid.uuid4(),
                {"group_id": floor},
            )
            replace_principal_grants(
                db_session,
                project.id,
                actor,
                source_kind="direct",
                source_id=uuid.uuid4(),
                key_ids=[defined.keys["allowed"]],
            )
        db_session.commit()
        guard_identity_snapshot(
            db_session, project=project, mapping=mapping, rows=rows, config=GUARD
        )
        rows[0]["team"] = "different"
        with pytest.raises(ManagedPipelineValidationError, match="evidence changed"):
            guard_identity_snapshot(
                db_session, project=project, mapping=mapping, rows=rows, config=GUARD
            )


def test_guarded_mapping_creates_a_new_group(db_session, project):
    _, _, _ = seed(db_session, project)
    rows = [{"group_id": "new", "record_id": "new-a", "clock": "10:00", "team": "home"}]
    table = ingest(db_session, project, pd.DataFrame(rows), "new_plays")
    _mapping(
        db_session,
        table,
        entity_type="play",
        identity_columns=["record_id"],
        name_column="record_id",
        property_mappings=[
            {"column": f, "property": f, "type": "string"}
            for f in ("group_id", "record_id", "clock", "team")
        ],
    )
    db_session.commit()
    with branch_worker_scope(db_session):
        result = runtime.apply_tables(
            db_session,
            project=project,
            tables=[table],
            actor_id=project.owner_id,
            identity_guard=GUARD,
            require_resolved=True,
        )
        db_session.flush()
        entity = db_session.exec(
            select(Entity).where(
                col(Entity.project_id) == project.id, col(Entity.canonical_name) == "new-a"
            )
        ).one()
        assert entity.properties["team"] == "home"
        assert result.totals()["rows_failed"] == 0


def test_guard_respects_the_selected_branch(db_session, project):
    from backend.core.ontology.branch_scope import selected_branch_scope
    from backend.models.project_branches import ProjectBranch

    _, mapping, _ = seed(db_session, project)
    branch = ProjectBranch(project_id=project.id, tenant_id=project.tenant_id, name="branch")
    db_session.add(branch)
    db_session.commit()
    row = {"group_id": "branch game", "record_id": "one", "clock": "10:00", "team": "home"}
    with selected_branch_scope(branch.id), branch_worker_scope(db_session):
        db_session.add(
            Entity(
                tenant_id=project.tenant_id,
                project_id=project.id,
                project_branch_id=branch.id,
                entity_type="play",
                canonical_name="one",
                properties={**row, "team": "away"},
            )
        )
        db_session.flush()
        with pytest.raises(ManagedPipelineValidationError, match="evidence changed"):
            guard_identity_snapshot(
                db_session, project=project, mapping=mapping, rows=[row], config=GUARD
            )
    with branch_worker_scope(db_session):
        guard_identity_snapshot(
            db_session, project=project, mapping=mapping, rows=[row], config=GUARD
        )


def test_guard_rejects_a_cross_group_identity_collision(db_session, project):
    _, mapping, _ = seed(db_session, project)
    row = {"group_id": "another", "record_id": "a", "clock": "10:00", "team": "home"}
    with (
        branch_worker_scope(db_session),
        pytest.raises(ManagedPipelineValidationError, match="ambiguous"),
    ):
        guard_identity_snapshot(
            db_session, project=project, mapping=mapping, rows=[row], config=GUARD
        )


def test_guard_rejects_existing_records_without_group_identity(db_session, project):
    _, mapping, _ = seed(db_session, project)
    db_session.add(
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="play",
            canonical_name="unknown",
            properties={"record_id": "unknown"},
        )
    )
    db_session.commit()
    row = {"group_id": "another", "record_id": "new", "clock": "10:00", "team": "home"}
    with (
        branch_worker_scope(db_session),
        pytest.raises(ManagedPipelineValidationError, match="ambiguous"),
    ):
        guard_identity_snapshot(
            db_session, project=project, mapping=mapping, rows=[row], config=GUARD
        )


def test_guard_configuration_is_checked_when_a_pipeline_is_saved(db_session, project):
    from backend.modules.managed_pipelines.validation.refs import validate_node_config

    node = SimpleNamespace(
        node_type="datatable_materialization",
        node_key="map",
        enabled=True,
        dependencies=[{"node_key": "predict"}],
        config={"mode": "apply_mapping", "identity_guard": GUARD},
    )
    validate_node_config(db_session, project, node)
    node.config["identity_guard"] = {"group_column": "group_id", "identity_column": "record_id"}
    with pytest.raises(ManagedPipelineValidationError, match="Invalid record identity guard"):
        validate_node_config(db_session, project, node)
