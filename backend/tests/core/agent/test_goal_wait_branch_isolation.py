"""Branch isolation for background work admitted by a goal wait."""

from sqlmodel import Session

from backend.core.agent.goal_wait_kinds import WAIT_KIND_ENTITY_RESOLUTION_RUN, WaitScope
from backend.core.agent.goal_wait_subjects import probe_subject
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.knowledge.identity_resolution import (
    RESOLUTION_RUN_RUNNING,
    EntityResolutionContract,
    EntityResolutionRun,
)
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project


def test_goal_wait_probe_does_not_read_a_sibling_branch_run(
    db_session: Session, project: Project
) -> None:
    project_id, tenant_id = project.id, project.tenant_id
    branch = ProjectBranch(project_id=project_id, tenant_id=tenant_id, name="Wait branch")
    sibling = ProjectBranch(project_id=project_id, tenant_id=tenant_id, name="Sibling")
    db_session.add_all([branch, sibling])
    db_session.commit()
    branch_id, sibling_id = branch.id, sibling.id
    with selected_branch_scope(branch_id):
        contract = EntityResolutionContract(
            project_id=project_id, tenant_id=tenant_id, entity_type_name="Person"
        )
        db_session.add(contract)
        db_session.commit()
        run = EntityResolutionRun(
            project_id=project_id,
            tenant_id=tenant_id,
            contract_id=contract.id,
            contract_version=contract.version,
            entity_type_name="Person",
            status=RESOLUTION_RUN_RUNNING,
        )
        db_session.add(run)
        db_session.commit()
        run_id = run.id
    db_session.expunge_all()
    scope = WaitScope(project_id=project_id, tenant_id=tenant_id)
    for selected, expected in ((None, False), (sibling_id, False), (branch_id, True)):
        with selected_branch_scope(selected), Session(db_session.bind) as session:
            assert (
                probe_subject(session, WAIT_KIND_ENTITY_RESOLUTION_RUN, run_id, scope).exists
                is expected
            )
