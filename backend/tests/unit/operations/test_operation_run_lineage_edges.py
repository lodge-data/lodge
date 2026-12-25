"""Lineage edges for function-backed operation runs.

Covers the two gaps closed here:

- Input edges: ``ENTITY -> ONTOLOGY_OPERATION`` (``consumed_by``) from every
  entity in a function adapter's stored graph snapshot to the run that read
  it.
- Output edges: ``ONTOLOGY_OPERATION -> ENTITY`` (``produces``,
  ``edge_metadata.action == "updated"``) from a run to an entity whose
  properties ``update_target_properties`` wrote.

Both must be idempotent on retry, tenant- and branch-scoped, and visible
through the ordinary lineage read path (``upstream_of`` / ``downstream_of``).
"""

from __future__ import annotations

import uuid

from sqlmodel import Session, col, select

from backend.core.authz.builtin_roles import BUILTIN_ROLE_CAPABILITIES
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.assets.edges import AssetEdge
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.entity_type_definitions import (
    STRATUM_OPERATIONAL,
    EntityTypeDefinition,
)
from backend.models.knowledge.ontology_operation_input_snapshots import (
    OntologyOperationInputSnapshot,
)
from backend.models.knowledge.ontology_operations import OntologyOperationRun
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.lineage import downstream_of, upstream_of
from backend.modules.ontology.operations import (
    create_operation_run,
    create_operation_type,
    execute_operation_run,
)
from backend.modules.ontology.operations.effects_lineage import (
    _record_function_run_input_lineage,
    _record_operation_property_update_lineage,
)
from backend.modules.ontology.operations.input_snapshots import encode_snapshot
from backend.scripts.backfills.backfill_function_run_input_lineage import (
    backfill_function_run_input_lineage,
)


def _seed_graph(session: Session, project: Project):
    session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="decision_study",
            display_name="Decision study",
            stratum=STRATUM_OPERATIONAL,
            operational_config={
                "enabled": True,
                "initial_state": "draft",
                "states": [{"name": "draft", "display_name": "Draft"}],
            },
        )
    )
    study = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="decision_study",
        canonical_name="Vehicle trade",
        properties={},
    )
    parameter = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="engineering_parameter",
        canonical_name="Wheel radius",
        properties={"value": 0.1625, "unit": "m"},
    )
    session.add_all([study, parameter])
    session.flush()
    relationship = EntityRelationship(
        tenant_id=project.tenant_id,
        project_id=project.id,
        from_entity_id=study.id,
        to_entity_id=parameter.id,
        relationship_type="depends_on",
        review_status="manual_asserted",
        properties={"role": "mobility_input"},
    )
    session.add(relationship)
    session.flush()
    return study, parameter, relationship


def _create_scoring_operation(session, project, admin_user, function):
    return create_operation_type(
        session,
        project=project,
        name="score_vehicle_trade",
        display_name="Score vehicle trade",
        target_entity_type="decision_study",
        parameter_schema={
            "type": "object",
            "properties": {"recommendation": {"type": "string"}},
        },
        approval_policy={"requires_approval": False, "allow_auto_execute": True},
        execution_adapter="function",
        adapter_config={
            "function_id": str(function.id),
            "graph_snapshot": {
                "relationship_types": ["depends_on"],
                "max_hops": 2,
                "max_entities": 10,
                "max_relationships": 10,
            },
            "output_parameters": ["recommendation"],
        },
        effect_schema={
            "version": 1,
            "effects": [
                {
                    "kind": "update_target_properties",
                    "properties": {"recommended_option": {"parameter": "recommendation"}},
                }
            ],
        },
        actor_id=admin_user.id,
    )


def _run_scoring_operation(db_session, project, admin_user, monkeypatch):
    from backend.models.automation import Function

    study, parameter, relationship = _seed_graph(db_session, project)
    function = Function(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Score vehicle trade",
        source_code='def main(context):\n    return {"outputs": []}\n',
    )
    db_session.add(function)
    db_session.flush()
    operation = _create_scoring_operation(db_session, project, admin_user, function)

    monkeypatch.setattr(
        "backend.modules.managed_pipelines.function_runtime.preview_function_source",
        lambda *_args, **_kwargs: {
            "outputs": [],
            "operation_parameters": {"recommendation": "80 Ah"},
        },
    )
    run = create_operation_run(
        db_session,
        operation_type=operation,
        target_entity=study,
        parameters={},
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
    )
    execute_operation_run(
        db_session,
        run=run,
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
    )
    db_session.flush()
    return run, study, parameter, relationship


def test_function_run_records_input_and_output_lineage_edges(
    db_session: Session, project: Project, admin_user, monkeypatch
) -> None:
    run, study, parameter, _relationship = _run_scoring_operation(
        db_session, project, admin_user, monkeypatch
    )

    input_edges = upstream_of(
        db_session,
        asset_kind=AssetKind.ONTOLOGY_OPERATION,
        asset_id=run.id,
        tenant_id=run.tenant_id,
    )
    consumed = {edge.upstream_id: edge for edge in input_edges if edge.edge_type == "consumed_by"}
    assert set(consumed) == {study.id, parameter.id}
    for edge in consumed.values():
        assert edge.upstream_kind == AssetKind.ENTITY.value
        assert edge.tenant_id == run.tenant_id
        assert edge.locator is None
        assert edge.downstream_locator is None

    output_edges = downstream_of(
        db_session,
        asset_kind=AssetKind.ONTOLOGY_OPERATION,
        asset_id=run.id,
        tenant_id=run.tenant_id,
    )
    produced = [edge for edge in output_edges if edge.edge_type == "produces"]
    assert len(produced) == 1
    produced_edge = produced[0]
    assert produced_edge.downstream_id == study.id
    assert produced_edge.downstream_kind == AssetKind.ENTITY.value
    assert produced_edge.edge_metadata["action"] == "updated"
    assert produced_edge.downstream_locator == {"properties": ["recommended_option"]}
    assert produced_edge.tenant_id == run.tenant_id


def test_property_update_lineage_is_idempotent_and_skips_empty_properties(
    db_session: Session, project: Project, admin_user, monkeypatch
) -> None:
    run, study, _parameter, _relationship = _run_scoring_operation(
        db_session, project, admin_user, monkeypatch
    )

    def _produces_count() -> int:
        return len(
            db_session.exec(
                select(AssetEdge)
                .where(col(AssetEdge.upstream_kind) == AssetKind.ONTOLOGY_OPERATION.value)
                .where(col(AssetEdge.upstream_id) == run.id)
                .where(col(AssetEdge.edge_type) == "produces")
            ).all()
        )

    before = _produces_count()
    assert before == 1

    # Re-running the same effect (e.g. a retried worker) must not stack a
    # second edge.
    _record_operation_property_update_lineage(
        db_session,
        run=run,
        entity=study,
        effect_index=0,
        properties={"recommended_option": "80 Ah"},
    )
    db_session.flush()
    assert _produces_count() == before

    # An empty property map is a no-op update; it must not record a
    # provenance edge with no properties.
    _record_operation_property_update_lineage(
        db_session,
        run=run,
        entity=study,
        effect_index=1,
        properties={},
    )
    db_session.flush()
    assert _produces_count() == before


def test_function_run_input_lineage_is_idempotent_on_retry(
    db_session: Session, project: Project, admin_user, monkeypatch
) -> None:
    run, study, parameter, _relationship = _run_scoring_operation(
        db_session, project, admin_user, monkeypatch
    )

    def _consumed_count() -> int:
        return len(
            db_session.exec(
                select(AssetEdge)
                .where(col(AssetEdge.downstream_kind) == AssetKind.ONTOLOGY_OPERATION.value)
                .where(col(AssetEdge.downstream_id) == run.id)
                .where(col(AssetEdge.edge_type) == "consumed_by")
            ).all()
        )

    before = _consumed_count()
    assert before == 2

    snapshot = {
        "entities": [{"id": str(study.id)}, {"id": str(parameter.id)}],
        "relationships": [],
    }
    recorded_again = _record_function_run_input_lineage(db_session, run=run, snapshot=snapshot)
    db_session.flush()
    assert recorded_again == 2
    assert _consumed_count() == before


def test_function_run_edges_are_tenant_and_branch_scoped(
    db_session: Session, project: Project, admin_user, monkeypatch
) -> None:
    run, study, parameter, _relationship = _run_scoring_operation(
        db_session, project, admin_user, monkeypatch
    )

    edges = db_session.exec(
        select(AssetEdge).where(
            col(AssetEdge.upstream_id).in_([study.id, parameter.id, run.id])
            | col(AssetEdge.downstream_id).in_([study.id, parameter.id, run.id])
        )
    ).all()
    assert edges
    for edge in edges:
        assert edge.tenant_id == project.tenant_id
        # These fixtures run on Main (no branch checked out).
        assert edge.project_branch_id is None


def test_backfill_records_edges_for_historical_snapshot_and_is_idempotent(
    db_session: Session, project: Project, admin_user
) -> None:
    """A run stored before this feature existed has a snapshot but no edges.

    The backfill script must record the same edges the live path would have,
    through the identical recording helper, and re-running it must not
    duplicate them.
    """
    study, parameter, _relationship = _seed_graph(db_session, project)
    operation_type = create_operation_type(
        db_session,
        project=project,
        name="score_vehicle_trade_legacy",
        display_name="Score vehicle trade (legacy)",
        target_entity_type="decision_study",
        actor_id=admin_user.id,
    )
    run = OntologyOperationRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        operation_type_id=operation_type.id,
        target_entity_id=study.id,
        status="succeeded",
        parameters={},
        proposed_by=admin_user.id,
        executed_by=admin_user.id,
    )
    db_session.add(run)
    db_session.flush()

    snapshot = {
        "schema_version": 1,
        "root_entity_id": str(study.id),
        "entities": [
            {
                "id": str(study.id),
                "entity_type": "decision_study",
                "canonical_name": study.canonical_name,
                "properties": {},
            },
            {
                "id": str(parameter.id),
                "entity_type": "engineering_parameter",
                "canonical_name": parameter.canonical_name,
                "properties": parameter.properties,
            },
        ],
        "relationships": [],
        "traversal": {"max_hops": 2},
    }
    encoded, sha256 = encode_snapshot(snapshot)
    run.result = {"graph_snapshot_sha256": sha256}
    db_session.add(run)
    with selected_branch_scope(run.project_branch_id):
        db_session.execute(
            OntologyOperationInputSnapshot.__table__.insert().values(
                id=uuid.uuid4(),
                tenant_id=run.tenant_id,
                project_id=run.project_id,
                project_branch_id=run.project_branch_id,
                operation_run_id=run.id,
                sha256=sha256,
                snapshot=encoded.decode(),
            )
        )
    db_session.commit()

    def _consumed_count() -> int:
        return len(
            db_session.exec(
                select(AssetEdge)
                .where(col(AssetEdge.downstream_kind) == AssetKind.ONTOLOGY_OPERATION.value)
                .where(col(AssetEdge.downstream_id) == run.id)
                .where(col(AssetEdge.edge_type) == "consumed_by")
            ).all()
        )

    assert _consumed_count() == 0

    dry_run_result = backfill_function_run_input_lineage(
        db_session, project_id=project.id, apply=False
    )
    assert dry_run_result["edges_recorded"] == 2
    db_session.commit()
    # Dry run must not persist anything.
    assert _consumed_count() == 0

    applied_result = backfill_function_run_input_lineage(
        db_session, project_id=project.id, apply=True
    )
    assert applied_result["edges_recorded"] == 2
    assert _consumed_count() == 2

    # Re-running (e.g. against a project with a mix of backfilled and
    # not-yet-backfilled runs) must not duplicate edges.
    rerun_result = backfill_function_run_input_lineage(
        db_session, project_id=project.id, apply=True
    )
    assert rerun_result["edges_recorded"] == 2
    assert _consumed_count() == 2


def _produces_edges_for_run(db_session: Session, run) -> list[AssetEdge]:
    return list(
        db_session.exec(
            select(AssetEdge)
            .where(col(AssetEdge.upstream_kind) == AssetKind.ONTOLOGY_OPERATION.value)
            .where(col(AssetEdge.upstream_id) == run.id)
            .where(col(AssetEdge.edge_type) == "produces")
        ).all()
    )


def test_adjust_target_numeric_properties_records_property_update_lineage(
    db_session: Session, project: Project, admin_user
) -> None:
    """Numeric adjustments mutate an existing entity's properties too.

    Same shape of gap as ``update_target_properties``: the write goes through
    ``apply_action_writeback`` on an already-existing entity, so it must get
    the same produces/updated edge.
    """
    db_session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="athlete_ranking",
            display_name="Athlete Ranking",
            stratum=STRATUM_OPERATIONAL,
            operational_config={
                "enabled": True,
                "initial_state": "active",
                "states": [{"name": "active", "display_name": "Active"}],
            },
        )
    )
    ranking = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="athlete_ranking",
        canonical_name="Athlete A ranking",
        properties={"upvotes": 4, "score": 2},
    )
    db_session.add(ranking)
    db_session.commit()
    db_session.refresh(ranking)

    operation_type = create_operation_type(
        db_session,
        project=project,
        name="upvote_athlete",
        display_name="Upvote athlete",
        target_entity_type="athlete_ranking",
        approval_policy={"requires_approval": False, "allow_auto_execute": True},
        execution_adapter="noop",
        effect_schema={
            "version": 1,
            "effects": [
                {
                    "kind": "adjust_target_numeric_properties",
                    "adjustments": {"upvotes": {"value": 1}},
                }
            ],
        },
        actor_id=admin_user.id,
    )
    run = create_operation_run(
        db_session,
        operation_type=operation_type,
        target_entity=ranking,
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
    )
    execute_operation_run(
        db_session,
        run=run,
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
    )
    db_session.flush()

    produced = _produces_edges_for_run(db_session, run)
    assert len(produced) == 1
    assert produced[0].downstream_id == ranking.id
    assert produced[0].edge_metadata["action"] == "updated"
    assert produced[0].downstream_locator == {"properties": ["upvotes"]}


def test_update_entity_records_property_update_lineage_on_linked_entity(
    db_session: Session, project: Project, admin_user
) -> None:
    """``update_entity``/``update_entity_state`` can write a DIFFERENT entity
    than the run's own target (e.g. every recipient a ``linked_all:<rel>``
    ref resolves to). Each written entity must get its own produces/updated
    edge from the run.
    """
    db_session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="task",
            display_name="Task",
            stratum=STRATUM_OPERATIONAL,
            operational_config={
                "enabled": True,
                "initial_state": "open",
                "states": [{"name": "open", "display_name": "Open"}],
            },
        )
    )
    task = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="task",
        canonical_name="Ship the report",
        properties={},
    )
    assignee = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="Reviewer",
        properties={},
    )
    db_session.add_all([task, assignee])
    db_session.flush()
    db_session.add(
        EntityRelationship(
            tenant_id=project.tenant_id,
            project_id=project.id,
            from_entity_id=task.id,
            to_entity_id=assignee.id,
            relationship_type="assigned_to",
            properties={},
        )
    )
    db_session.commit()
    db_session.refresh(task)
    db_session.refresh(assignee)

    operation_type = create_operation_type(
        db_session,
        project=project,
        name="notify_assignee",
        display_name="Notify assignee",
        target_entity_type="task",
        approval_policy={"requires_approval": False, "allow_auto_execute": True},
        execution_adapter="noop",
        effect_schema={
            "version": 1,
            "effects": [
                {
                    "kind": "update_entity",
                    "entity_ref": "linked:assigned_to",
                    "properties": {"notified": {"value": True}},
                }
            ],
        },
        actor_id=admin_user.id,
    )
    run = create_operation_run(
        db_session,
        operation_type=operation_type,
        target_entity=task,
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
    )
    execute_operation_run(
        db_session,
        run=run,
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
    )
    db_session.flush()

    produced = _produces_edges_for_run(db_session, run)
    assert len(produced) == 1
    assert produced[0].downstream_id == assignee.id
    assert produced[0].edge_metadata["action"] == "updated"
    assert produced[0].downstream_locator == {"properties": ["notified"]}


def test_swap_entity_properties_records_lineage_for_both_entities(
    db_session: Session, project: Project, admin_user
) -> None:
    """A property swap writes two existing entities; both need their own edge."""
    db_session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="athlete_ranking",
            display_name="Athlete Ranking",
            stratum=STRATUM_OPERATIONAL,
            operational_config={
                "enabled": True,
                "initial_state": "active",
                "states": [{"name": "active", "display_name": "Active"}],
            },
        )
    )
    first = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="athlete_ranking",
        canonical_name="first",
        properties={"rank_position": 1},
    )
    second = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="athlete_ranking",
        canonical_name="second",
        properties={"rank_position": 2},
    )
    db_session.add_all([first, second])
    db_session.commit()
    db_session.refresh(first)
    db_session.refresh(second)

    operation_type = create_operation_type(
        db_session,
        project=project,
        name="swap_athlete_rank",
        display_name="Swap athlete rank",
        target_entity_type="athlete_ranking",
        parameter_schema={
            "type": "object",
            "properties": {"neighbor_entity_id": {"type": "string", "format": "uuid"}},
            "required": ["neighbor_entity_id"],
            "additionalProperties": False,
        },
        approval_policy={"requires_approval": False, "allow_auto_execute": True},
        execution_adapter="noop",
        effect_schema={
            "version": 1,
            "effects": [
                {
                    "kind": "swap_entity_properties",
                    "entity_ref": "param:neighbor_entity_id",
                    "properties": ["rank_position"],
                }
            ],
        },
        actor_id=admin_user.id,
    )
    run = create_operation_run(
        db_session,
        operation_type=operation_type,
        target_entity=first,
        parameters={"neighbor_entity_id": str(second.id)},
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
    )
    execute_operation_run(
        db_session,
        run=run,
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
    )
    db_session.flush()

    produced = _produces_edges_for_run(db_session, run)
    assert {edge.downstream_id for edge in produced} == {first.id, second.id}
    for edge in produced:
        assert edge.edge_metadata["action"] == "updated"
        assert edge.downstream_locator == {"properties": ["rank_position"]}

