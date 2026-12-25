"""Readiness refuses a merge that would leave model serving behind or broken.

A branch deployment is branch history: its row is purged with the branch, so a
live one would keep serving (and billing) with nothing tracking it, and
configuration the merge promotes must not name one.
"""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.access.users import User
from backend.models.knowledge.identity_resolution import EntityResolutionContract
from backend.models.knowledge.ontology_operations import OntologyOperationTypeDefinition
from backend.models.modeling.serving import ModelDeployment
from backend.models.projects.projects import Project
from backend.modules.project_branches.branch_checks_global import open_branch_runs
from backend.modules.project_branches.merge_serving_readiness import serving_citation_check
from backend.modules.project_branches.purge import purge_branch_state
from backend.tests.integration.branches.branch_merge_helpers import new_branch
from backend.tests.integration.modeling.test_modeling_inference import _seed_ready_deployment
from backend.tests.support.model_inference_fixtures import model_actor as model_actor

pytestmark = pytest.mark.integration


def _inference_operation(project: Project, deployment_id) -> OntologyOperationTypeDefinition:
    return OntologyOperationTypeDefinition(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="score_account",
        display_name="Score account",
        target_entity_type="account",
        execution_adapter="model_inference",
        adapter_config={
            "deployment_id": str(deployment_id),
            "input_mapping": {"value": {"source": "target_property", "key": "value"}},
            "output_mapping": {"score": "prediction"},
        },
    )


def _branch_deployment(db_session: Session, main_deployment: ModelDeployment) -> ModelDeployment:
    deployment = ModelDeployment(
        **{
            column: getattr(main_deployment, column)
            for column in ModelDeployment.__table__.columns.keys()
            if column not in {"id", "project_branch_id", "created_at", "updated_at"}
        }
    )
    deployment.provider_app_name = "lodge-md-branch"
    db_session.add(deployment)
    db_session.commit()
    return deployment


def test_live_branch_deployment_and_its_citations_block_the_merge(
    db_session: Session, project: Project, admin_user: User
) -> None:
    main_deployment = _seed_ready_deployment(db_session, project=project, actor=admin_user)
    branch = new_branch(db_session, project)
    with selected_branch_scope(branch.id):
        # Main's live deployment is Main's business, not the branch's.
        assert open_branch_runs(db_session) == []
        cited_main = _inference_operation(project, main_deployment.id)
        db_session.add(cited_main)
        db_session.commit()
        assert serving_citation_check(db_session, branch)["status"] == "passed"

        # The branch deploys Main's released model on its own channel.
        deployment = _branch_deployment(db_session, main_deployment)
        assert deployment.project_branch_id == branch.id
        deployment_id = deployment.id
        assert open_branch_runs(db_session) == [("model deployment", deployment_id)]
        cited_main.adapter_config = {
            **cited_main.adapter_config,
            "deployment_id": str(deployment_id),
        }
        db_session.add(cited_main)
        db_session.commit()
        verdict = serving_citation_check(db_session, branch)

    assert verdict["status"] == "failed"
    assert verdict["examples"] == [f"operation type score_account: deployment {deployment_id}"]


def _scorer_contract(
    project: Project, *, version: int, enabled: bool, deployment_id
) -> EntityResolutionContract:
    return EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="organization",
        version=version,
        enabled=enabled,
        strategy="probabilistic_auto",
        metadata_json={"learned_scorer_deployment_id": str(deployment_id)},
    )


def test_a_retired_contract_version_naming_a_branch_deployment_does_not_block(
    db_session: Session, project: Project, admin_user: User
) -> None:
    """A superseded version is history: it names the deployment it ran on, and
    can never run again because the version in force names another one."""

    main_deployment = _seed_ready_deployment(db_session, project=project, actor=admin_user)
    branch = new_branch(db_session, project)
    with selected_branch_scope(branch.id):
        branch_deployment_id = _branch_deployment(db_session, main_deployment).id
        retired = _scorer_contract(
            project, version=1, enabled=False, deployment_id=branch_deployment_id
        )
        in_force = _scorer_contract(
            project, version=2, enabled=True, deployment_id=main_deployment.id
        )
        db_session.add_all([retired, in_force])
        db_session.commit()
        passed = serving_citation_check(db_session, branch)

        # The version in force naming the branch deployment still blocks.
        in_force.metadata_json = {"learned_scorer_deployment_id": str(branch_deployment_id)}
        db_session.commit()
        failed = serving_citation_check(db_session, branch)

    assert passed["status"] == "passed"
    assert failed["status"] == "failed"
    assert failed["examples"] == [
        f"resolution contract scorer organization: deployment {branch_deployment_id}"
    ]


def test_a_disabled_contract_with_no_version_in_force_does_not_block(
    db_session: Session, project: Project, admin_user: User
) -> None:
    """With nothing in force a run of a disabled version is refused outright."""

    main_deployment = _seed_ready_deployment(db_session, project=project, actor=admin_user)
    branch = new_branch(db_session, project)
    with selected_branch_scope(branch.id):
        branch_deployment_id = _branch_deployment(db_session, main_deployment).id
        db_session.add(
            _scorer_contract(project, version=1, enabled=False, deployment_id=branch_deployment_id)
        )
        db_session.commit()
        verdict = serving_citation_check(db_session, branch)

    assert verdict["status"] == "passed"


def test_purge_refuses_a_branch_with_a_live_deployment(
    db_session: Session, project: Project, admin_user: User
) -> None:
    main_deployment = _seed_ready_deployment(db_session, project=project, actor=admin_user)
    branch = new_branch(db_session, project)
    with selected_branch_scope(branch.id):
        deployment_id = _branch_deployment(db_session, main_deployment).id

    with pytest.raises(ValueError, match="live model deployment"):
        purge_branch_state(db_session, branch_id=branch.id)
    db_session.rollback()
    db_session.execute(
        text("UPDATE model_deployments SET status = 'stopped' WHERE id = :id"),
        {"id": deployment_id},
    )
    purge_branch_state(db_session, branch_id=branch.id)
