"""Root-relative input selection preserves explicit scope and fail-closed admission."""

import copy

import pytest

from backend.modules.ontology.operations.errors import OperationValidationError
from backend.modules.ontology.operations.function_graph_config import validate_graph_snapshot_config
from backend.modules.ontology.operations.function_graph_selection import select_snapshot_entities


def graph():
    return {
        "root_entity_id": "root",
        "entities": [
            {"id": "root", "entity_type": "reading", "properties": {"batch": 1}},
            {"id": "same", "entity_type": "reading", "properties": {"batch": 1.0}},
            {"id": "other", "entity_type": "reading", "properties": {"batch": 2}},
            {"id": "group", "entity_type": "group", "properties": {}},
        ],
        "relationships": [
            {"id": key, "from_entity_id": key, "to_entity_id": "group"}
            for key in ("root", "same", "other")
        ],
        "traversal": {},
    }


def test_selection_records_scope_and_keeps_only_induced_relationships():
    snapshot = graph()
    matches = {"reading": ["batch"]}
    assert select_snapshot_entities(snapshot, matches) == {"root", "same", "group"}
    assert [row["id"] for row in snapshot["relationships"]] == ["root", "same"]
    assert snapshot["traversal"]["entity_property_matches_root"] == matches


def test_no_selection_keeps_the_exact_existing_snapshot():
    snapshot = graph()
    before = copy.deepcopy(snapshot)
    select_snapshot_entities(snapshot, None)
    assert snapshot == before


@pytest.mark.parametrize("missing", ["root", "same", "other"])
def test_missing_projection_is_not_a_nonmatching_value(missing):
    snapshot = graph()
    next(e for e in snapshot["entities"] if e["id"] == missing)["properties"] = {}
    with pytest.raises(OperationValidationError, match="property projections"):
        select_snapshot_entities(snapshot, {"reading": ["batch"]})


@pytest.mark.parametrize("value,kept", [(True, False), (None, False), ("1", False), (1.0, True)])
def test_matching_preserves_json_scalar_types(value, kept):
    snapshot = graph()
    snapshot["entities"][1]["properties"]["batch"] = value
    ids = select_snapshot_entities(snapshot, {"reading": ["batch"]})
    assert ("same" in ids) is kept


@pytest.mark.parametrize("value", [[1], {"value": 1}, float("nan"), float("inf")])
def test_non_scalar_matching_fails(value):
    snapshot = graph()
    snapshot["entities"][1]["properties"]["batch"] = value
    with pytest.raises(OperationValidationError, match="scalar"):
        select_snapshot_entities(snapshot, {"reading": ["batch"]})


@pytest.mark.parametrize("matches", [[], {"reading": ["batch", "batch"]}, {"*": [""]}])
def test_selection_config_is_validated(matches):
    with pytest.raises(OperationValidationError):
        validate_graph_snapshot_config({"entity_property_matches_root": matches})


@pytest.mark.parametrize("bounded", [False, True])
@pytest.mark.parametrize("temporal_overlay", [False, True])
def test_operation_evaluates_and_stores_selected_graph_after_admission(
    db_session, project, admin_user, monkeypatch, bounded, temporal_overlay
):
    from backend.core.authz.builtin_roles import BUILTIN_ROLE_CAPABILITIES
    from backend.models.knowledge.entities import Entity, EntityRelationship
    from backend.modules.ontology.operations import (
        create_operation_run,
        create_operation_type,
        execute_operation_run,
    )
    from backend.modules.ontology.operations.input_snapshots import load_verified_input_snapshot
    from backend.tests.unit.network.test_operation_function_graph_projection import _seed_projected_graph

    root, same, edge, function = _seed_projected_graph(db_session, project)
    root.properties = {"batch": "red"}
    same.properties = {"batch": "red"}
    other = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type=same.entity_type,
        canonical_name="Other batch",
        properties={"batch": "blue"},
    )
    db_session.add_all([root, same, other])
    db_session.flush()
    other_edge = EntityRelationship(
        tenant_id=project.tenant_id,
        project_id=project.id,
        from_entity_id=root.id,
        to_entity_id=other.id,
        relationship_type=edge.relationship_type,
        review_status="manual_asserted",
        properties={},
    )
    db_session.add(other_edge)
    db_session.flush()
    config = {
        "max_hops": 2,
        "max_entities": 2 if bounded else 3,
        "entity_property_matches_root": {same.entity_type: ["batch"]},
        "entity_property_fields": {"*": ["batch"]},
    }
    operation = create_operation_type(
        db_session,
        project=project,
        name="compare_selected_batch",
        display_name="Compare batch",
        target_entity_type=root.entity_type,
        approval_policy={"requires_approval": False, "allow_auto_execute": True},
        execution_adapter="function",
        adapter_config={"function_id": str(function.id), "graph_snapshot": config},
        actor_id=admin_user.id,
    )
    captured = {}

    def evaluate(_session, *, inputs, **_kwargs):
        captured["graph"] = inputs[1]
        return {"outputs": []}

    monkeypatch.setattr(
        "backend.modules.managed_pipelines.function_runtime.preview_function_source", evaluate
    )
    if temporal_overlay:

        def overlay(_session, *, snapshot, **_kwargs):
            # The selected value is the overlaid measurement, not its stale shadow.
            for entity in snapshot["entities"]:
                if entity["id"] == str(other.id):
                    entity["properties"]["batch"] = "red"

        monkeypatch.setattr(
            "backend.modules.ontology.operations.function_graph_snapshot.add_timeseries_snapshot",
            overlay,
        )
    run = create_operation_run(
        db_session,
        operation_type=operation,
        target_entity=root,
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
    )
    if bounded:
        with pytest.raises(OperationValidationError, match="max_entities"):
            execute_operation_run(
                db_session,
                run=run,
                actor_id=admin_user.id,
                caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
            )
        assert not captured
        return
    execute_operation_run(
        db_session,
        run=run,
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
    )
    _, saved = load_verified_input_snapshot(db_session, run)
    expected = {str(root.id), str(same.id)}
    expected_edges = {str(edge.id)}
    if temporal_overlay:
        expected.add(str(other.id))
        expected_edges.add(str(other_edge.id))
    assert {e["id"] for e in saved["entities"]} == expected
    assert {e["id"] for e in saved["relationships"]} == expected_edges
    assert saved["entities"] == captured["graph"]["entities"]
    assert (
        saved["traversal"]["entity_property_matches_root"] == config["entity_property_matches_root"]
    )
