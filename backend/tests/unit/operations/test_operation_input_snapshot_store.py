"""Function-backed operation inputs live in the snapshot store, not in run.result."""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session, select

from backend.core.authz.builtin_roles import BUILTIN_ROLE_CAPABILITIES
from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.automation import Function
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.entity_type_definitions import (
    STRATUM_OPERATIONAL,
    EntityTypeDefinition,
)
from backend.models.knowledge.ontology_operation_input_snapshots import (
    OntologyOperationInputSnapshot,
)
from backend.models.knowledge.ontology_operations import OntologyOperationRun
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.modules.ontology.operations import (
    create_operation_run,
    create_operation_type,
    execute_operation_run,
)
from backend.modules.ontology.operations.errors import OperationValidationError
from backend.modules.ontology.operations.input_snapshots import (
    InputSnapshotIntegrityError,
    encode_snapshot,
    load_verified_input_snapshot,
)
from backend.modules.project_branches.merge_operation_runs import (
    promote_operation_input_snapshots,
)
from backend.tests.support.owner_privileges import schema_owner

_ADMIN = BUILTIN_ROLE_CAPABILITIES["admin"]
_EPISODE_SIZE = 300


def _seed_episode(session: Session, project: Project, *, evidence_bytes: int = 1_200):
    """An episode of ``_EPISODE_SIZE`` observations, each with realistic evidence text."""

    session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="episode",
            display_name="Episode",
            stratum=STRATUM_OPERATIONAL,
            operational_config={
                "enabled": True,
                "initial_state": "open",
                "states": [{"name": "open", "display_name": "Open"}],
            },
        )
    )
    episode = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="episode",
        canonical_name="Episode 12",
        properties={},
    )
    observations = [
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="observation",
            canonical_name=f"Observation {index}",
            properties={"sequence": index, "evidence": f"{index:04d}" + "e" * evidence_bytes},
        )
        for index in range(_EPISODE_SIZE)
    ]
    session.add(episode)
    session.add_all(observations)
    session.flush()
    session.add_all(
        EntityRelationship(
            tenant_id=project.tenant_id,
            project_id=project.id,
            from_entity_id=episode.id,
            to_entity_id=observation.id,
            relationship_type="observed",
            review_status="accepted",
            properties={},
        )
        for observation in observations
    )
    function = Function(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Summarize episode",
        source_code='def main(context):\n    return {"outputs": []}\n',
    )
    session.add(function)
    session.flush()
    return episode, function


def _operation(session: Session, project: Project, function: Function, admin_user):
    return create_operation_type(
        session,
        project=project,
        name="summarize_episode",
        display_name="Summarize episode",
        target_entity_type="episode",
        approval_policy={"requires_approval": False, "allow_auto_execute": True},
        execution_adapter="function",
        adapter_config={
            "function_id": str(function.id),
            "graph_snapshot": {
                "relationship_types": ["observed"],
                "max_hops": 1,
                "max_entities": 1_000,
                "max_relationships": 1_000,
            },
        },
        actor_id=admin_user.id,
    )


def _execute(session: Session, operation, target: Entity, admin_user) -> OntologyOperationRun:
    run = create_operation_run(
        session,
        operation_type=operation,
        target_entity=target,
        actor_id=admin_user.id,
        caller_capabilities=_ADMIN,
    )
    execute_operation_run(session, run=run, actor_id=admin_user.id, caller_capabilities=_ADMIN)
    session.flush()
    return run


def _capture_inputs(monkeypatch) -> dict:
    captured: dict = {}

    def evaluate(_session, *, inputs, **_kwargs):
        captured["snapshot"] = {key: value for key, value in inputs[1].items() if key != "kind"}
        return {"outputs": [], "summary": "300 observations reviewed"}

    monkeypatch.setattr(
        "backend.modules.managed_pipelines.function_runtime.preview_function_source",
        evaluate,
    )
    return captured


def _stored_rows(session: Session, project: Project) -> list[OntologyOperationInputSnapshot]:
    return list(
        session.exec(
            select(OntologyOperationInputSnapshot).where(
                OntologyOperationInputSnapshot.project_id == project.id
            )
        ).all()
    )


def test_a_snapshot_larger_than_the_result_bound_is_stored_and_the_run_succeeds(
    db_session: Session, project: Project, admin_user, monkeypatch
) -> None:
    episode, function = _seed_episode(db_session, project)
    operation = _operation(db_session, project, function, admin_user)
    captured = _capture_inputs(monkeypatch)

    run = _execute(db_session, operation, episode, admin_user)

    assert run.status == "succeeded", run.error
    snapshot = captured["snapshot"]
    encoded, digest = encode_snapshot(snapshot)
    assert len(encoded) > 256_000
    assert len(json.dumps(run.result).encode()) < 256_000
    assert "graph_snapshot" not in run.result
    index = run.result["graph_snapshot_index"]
    assert len(index["entity_ids"]) == _EPISODE_SIZE + 1
    assert index["entity_ids"] == [row["id"] for row in snapshot["entities"]]
    assert index["relationship_ids"] == [row["id"] for row in snapshot["relationships"]]
    assert index["root_entity_id"] == str(episode.id)
    row, stored = load_verified_input_snapshot(db_session, run)
    assert stored == snapshot
    assert row.snapshot.encode() == encoded
    assert row.sha256 == digest == run.result["graph_snapshot_sha256"]
    assert row.operation_run_id == run.id
    assert row.project_branch_id is None
    assert row.tenant_id == project.tenant_id


def test_each_run_stores_its_own_input(
    db_session: Session, project: Project, admin_user, monkeypatch
) -> None:
    episode, function = _seed_episode(db_session, project, evidence_bytes=10)
    operation = _operation(db_session, project, function, admin_user)
    _capture_inputs(monkeypatch)

    first = _execute(db_session, operation, episode, admin_user)
    second = _execute(db_session, operation, episode, admin_user)

    rows = _stored_rows(db_session, project)
    assert {row.operation_run_id for row in rows} == {first.id, second.id}
    assert first.result["graph_snapshot_sha256"] == second.result["graph_snapshot_sha256"]


def test_a_snapshot_over_its_own_bound_fails_visibly_before_the_function_runs(
    db_session: Session, project: Project, admin_user, monkeypatch
) -> None:
    episode, function = _seed_episode(db_session, project, evidence_bytes=10)
    operation = _operation(db_session, project, function, admin_user)
    captured = _capture_inputs(monkeypatch)
    monkeypatch.setattr(
        "backend.modules.ontology.operations.input_snapshots.MAX_INPUT_SNAPSHOT_BYTES",
        1_000,
    )

    with pytest.raises(OperationValidationError, match="input snapshot bound"):
        _execute(db_session, operation, episode, admin_user)

    assert "snapshot" not in captured
    assert _stored_rows(db_session, project) == []


def test_a_refused_result_rolls_back_the_stored_input(
    db_session: Session, project: Project, admin_user, monkeypatch
) -> None:
    episode, function = _seed_episode(db_session, project, evidence_bytes=10)
    operation = _operation(db_session, project, function, admin_user)
    monkeypatch.setattr(
        "backend.modules.managed_pipelines.function_runtime.preview_function_source",
        lambda *_args, **_kwargs: {"outputs": [], "dump": "x" * 300_000},
    )

    with pytest.raises(OperationValidationError, match="more than 256000 bytes"):
        _execute(db_session, operation, episode, admin_user)

    assert _stored_rows(db_session, project) == []


def test_stored_snapshot_content_is_immutable_but_its_labels_move(
    db_session: Session, project: Project, admin_user, monkeypatch
) -> None:
    episode, function = _seed_episode(db_session, project, evidence_bytes=10)
    operation = _operation(db_session, project, function, admin_user)
    _capture_inputs(monkeypatch)
    run = _execute(db_session, operation, episode, admin_user)
    row, _snapshot = load_verified_input_snapshot(db_session, run)

    for assignment, error in (
        ("snapshot = '{\"tampered\": true}'", "content is immutable"),
        ("sha256 = repeat('0', 64)", "content is immutable"),
        ("operation_run_id = gen_random_uuid()", "retain its logical identity"),
        ("created_at = now() - interval '1 day'", "content is immutable"),
    ):
        with pytest.raises(DBAPIError, match=error):
            with db_session.begin_nested():
                db_session.execute(
                    text(
                        f"UPDATE ontology_operation_input_snapshots SET {assignment} WHERE id = :id"
                    ),
                    {"id": row.id},
                )
    moved_tenant = uuid.uuid4()
    with db_session.begin_nested(), schema_owner(db_session):
        db_session.execute(
            text("UPDATE ontology_operation_input_snapshots SET tenant_id = :t WHERE id = :id"),
            {"t": moved_tenant, "id": row.id},
        )
    assert (
        db_session.execute(
            text("SELECT tenant_id FROM ontology_operation_input_snapshots WHERE id = :id"),
            {"id": row.id},
        ).scalar_one()
        == moved_tenant
    )


def test_a_tampered_digest_or_missing_row_does_not_verify(
    db_session: Session, project: Project, admin_user, monkeypatch
) -> None:
    episode, function = _seed_episode(db_session, project, evidence_bytes=10)
    operation = _operation(db_session, project, function, admin_user)
    _capture_inputs(monkeypatch)
    run = _execute(db_session, operation, episode, admin_user)
    original = dict(run.result)

    run.result = {**original, "graph_snapshot_sha256": "0" * 64}
    with pytest.raises(InputSnapshotIntegrityError):
        load_verified_input_snapshot(db_session, run)
    run.result = original
    load_verified_input_snapshot(db_session, run)

    other = _execute(db_session, operation, episode, admin_user)
    db_session.execute(
        text("DELETE FROM ontology_operation_input_snapshots WHERE operation_run_id = :run"),
        {"run": other.id},
    )
    with pytest.raises(InputSnapshotIntegrityError):
        load_verified_input_snapshot(db_session, other)


def _branch(session: Session, project: Project, name: str) -> ProjectBranch:
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=name,
        clock_at=datetime.now(timezone.utc),
    )
    session.add(branch)
    session.flush()
    return branch


def test_merge_relabels_the_inputs_of_promoted_runs_only(
    db_session: Session, project: Project, admin_user, monkeypatch
) -> None:
    episode, function = _seed_episode(db_session, project, evidence_bytes=10)
    operation = _operation(db_session, project, function, admin_user)
    _capture_inputs(monkeypatch)
    branch = _branch(db_session, project, "Snapshot branch")
    with project_branch_scope(branch.id):
        promoted = _execute(db_session, operation, episode, admin_user)
        kept = _execute(db_session, operation, episode, admin_user)
    db_session.info["allow_project_branch_promotion"] = True
    try:
        promoted.project_branch_id = None
        db_session.add(promoted)
        count = promote_operation_input_snapshots(
            db_session, branch_id=branch.id, operation_run_ids={promoted.id}
        )
        db_session.flush()
    finally:
        db_session.info.pop("allow_project_branch_promotion", None)

    assert count == 1
    labels = dict(
        db_session.execute(
            text(
                "SELECT operation_run_id, project_branch_id "
                "FROM ontology_operation_input_snapshots WHERE project_id = :project"
            ),
            {"project": project.id},
        ).all()
    )
    assert labels == {promoted.id: None, kept.id: branch.id}
    row, _snapshot = load_verified_input_snapshot(db_session, promoted)
    assert row.project_branch_id is None
