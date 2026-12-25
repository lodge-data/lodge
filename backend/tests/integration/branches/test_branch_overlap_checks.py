"""Integration tests for deterministic branch overlap and scratch-entity checks."""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session

from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.modules.ontology.entity_types import create_type_definition
from backend.modules.ontology.operations import create_operation_type
from backend.modules.ontology.relationship_types import create_relationship_type
from backend.modules.project_branches.branch_overlap_checks import (
    BRANCH_SAMPLE_ENTITIES_CHECK,
    OVERLAPPING_OPERATION_TYPES_CHECK,
    PARALLEL_RELATIONSHIP_TYPES_CHECK,
    branch_overlap_checks,
)
from backend.modules.project_branches.branches import enqueue_branch_run
from backend.modules.project_branches.merge import (
    claim_branch_run,
    complete_branch_run,
    execute_branch_run,
)
from backend.tests.integration.branches.branch_merge_helpers import commit_kinds, new_branch
from backend.tests.support.branch_worker import branch_worker_scope

pytestmark = pytest.mark.integration


def _seed_main_ontology(session: Session, project: Project) -> None:
    for name, display in (
        ("person", "Person"),
        ("organization", "Organization"),
        ("interaction", "Interaction"),
    ):
        create_type_definition(
            session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            name=name,
            display_name=display,
            properties=[{"name": "stage", "type": "string", "temporal": False}],
        )
    create_relationship_type(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="interaction_with_owner",
        display_name="Interaction with owner",
        from_entity_type="interaction",
        to_entity_type="person",
        cardinality="many_to_many",
    )
    create_operation_type(
        session,
        project=project,
        name="log_owner_interaction",
        display_name="Log owner interaction",
        target_entity_type="person",
        effect_schema={
            "effects": [
                {
                    "kind": "create_entity",
                    "entity_type": "interaction",
                    "ref": "created_note",
                    "canonical_name": {"value": "Note"},
                }
            ]
        },
    )
    session.commit()


def test_branch_overlap_checks_detect_parallel_types_ops_and_scratch_entities(
    db_session: Session, project: Project
) -> None:
    session = db_session
    _seed_main_ontology(session, project)
    branch = new_branch(session, project)

    # Clean branch with no authored changes emits no overlap checks.
    assert branch_overlap_checks(session, branch) == []

    with project_branch_scope(branch.id):
        # Parallel relationship type on same (interaction -> person) endpoints.
        create_relationship_type(
            session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="interaction_with_contact",
            display_name="Interaction with contact",
            from_entity_type="interaction",
            to_entity_type="person",
            cardinality="many_to_many",
        )
        # Parallel operation type on person creating an interaction.
        create_operation_type(
            session,
            project=project,
            name="log_contact_interaction",
            display_name="Log contact interaction",
            target_entity_type="person",
            effect_schema={
                "effects": [
                    {
                        "kind": "create_entity",
                        "entity_type": "interaction",
                        "ref": "note_row",
                        "canonical_name": {"value": "Contact note"},
                    }
                ]
            },
        )
        # Disjoint operation type on organization updating stage — must NOT false-positive.
        create_operation_type(
            session,
            project=project,
            name="set_org_stage",
            display_name="Set org stage",
            target_entity_type="organization",
            effect_schema={
                "effects": [
                    {
                        "kind": "update_target_properties",
                        "properties": {"stage": {"value": "active"}},
                    }
                ]
            },
        )
        # Two scratch entities with no source provenance.
        for label in ("ZZ Test Person", "ZZ Test Org"):
            session.add(
                Entity(
                    id=uuid.uuid4(),
                    tenant_id=project.tenant_id,
                    project_id=project.id,
                    project_branch_id=branch.id,
                    entity_type="person",
                    canonical_name=label,
                )
            )
        session.commit()

    checks = {item["name"]: item for item in branch_overlap_checks(session, branch)}
    assert set(checks) == {
        PARALLEL_RELATIONSHIP_TYPES_CHECK,
        OVERLAPPING_OPERATION_TYPES_CHECK,
        BRANCH_SAMPLE_ENTITIES_CHECK,
    }

    rel_check = checks[PARALLEL_RELATIONSHIP_TYPES_CHECK]
    assert rel_check["status"] == "failed"
    assert rel_check["reconcilable"] is True
    assert any(
        "interaction_with_contact" in ex and "interaction_with_owner" in ex
        for ex in rel_check["examples"]
    )

    op_check = checks[OVERLAPPING_OPERATION_TYPES_CHECK]
    assert op_check["status"] == "failed"
    assert op_check["count"] == 1
    assert any(
        "log_contact_interaction" in ex and "log_owner_interaction" in ex
        for ex in op_check["examples"]
    )
    assert not any("set_org_stage" in ex for ex in op_check["examples"])

    sample_check = checks[BRANCH_SAMPLE_ENTITIES_CHECK]
    assert sample_check["status"] == "passed"
    assert sample_check["informational"] is True
    assert sample_check["count"] == 2
    assert "ZZ Test Person" in sample_check["examples"]

    # System-worker summary omits entity names while keeping the count.
    worker_checks = {
        item["name"]: item
        for item in branch_overlap_checks(session, branch, include_details=False)
    }
    assert "examples" not in worker_checks[BRANCH_SAMPLE_ENTITIES_CHECK]
    assert worker_checks[BRANCH_SAMPLE_ENTITIES_CHECK]["count"] == 2


def test_branch_merge_blocks_on_overlap_unless_acknowledged(
    db_session: Session, project: Project
) -> None:
    session = db_session
    _seed_main_ontology(session, project)
    branch = new_branch(session, project)

    with project_branch_scope(branch.id):
        create_relationship_type(
            session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="interaction_with_guest",
            display_name="Interaction with guest",
            from_entity_type="interaction",
            to_entity_type="person",
            cardinality="many_to_many",
        )
        session.commit()

    commit_kinds(session, branch, {"relationship_type"})

    # Without acknowledge_overlaps, Check & merge refuses before touching Main.
    blocked_run = enqueue_branch_run(session, branch=branch, action="merge", actor_id=None)
    session.commit()
    claimed = claim_branch_run(session, run_id=blocked_run.id)
    assert claimed is not None
    with branch_worker_scope(session), pytest.raises(
        ValueError, match=PARALLEL_RELATIONSHIP_TYPES_CHECK
    ):
        execute_branch_run(session, run=claimed)
    blocked_run.status = "failed"
    branch.status = "active"
    session.add(blocked_run)
    session.add(branch)
    session.commit()

    # With acknowledge_overlaps=True, the merge succeeds and records the acknowledgement.
    acked_run = enqueue_branch_run(
        session, branch=branch, action="merge", actor_id=None, acknowledge_overlaps=True
    )
    session.commit()
    claimed = claim_branch_run(session, run_id=acked_run.id)
    assert claimed is not None
    with branch_worker_scope(session):
        report = execute_branch_run(session, run=claimed)
        complete_branch_run(
            session, run=claimed, lease_token=claimed.lease_token, report=report
        )
        session.commit()
    session.refresh(acked_run)
    assert acked_run.status == "succeeded"
