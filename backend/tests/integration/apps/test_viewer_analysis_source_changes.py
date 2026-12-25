"""Graph activation and effective membership writes revoke captured metrics."""

import pytest
from sqlalchemy import text

from backend.core.network.projections import viewer_analysis_authority as authority
from backend.models.knowledge.identity_resolution_graph import EntityGraphRevision
from backend.models.project_branches import ProjectBranch
from backend.tests.integration.access.test_operation_runs_access import _as
from backend.tests.integration.access.test_viewer_analysis_authority import job as job
from backend.tests.integration.access.test_viewer_analysis_authority import member as member
from backend.tests.integration.access.test_viewer_analysis_authority import publish
from backend.tests.support.database_roles import owner_role

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("source", ["main", "branch", "membership", "completion"])
def test_graph_head_and_materialization_changes_revoke_completed_analysis(
    db_session, project, member, job, monkeypatch, source
):
    request, projection, identifiers = job
    branch = ProjectBranch(project_id=project.id, tenant_id=project.tenant_id, name="Analysis")
    revision = EntityGraphRevision(
        project_id=project.id, tenant_id=project.tenant_id, revision_number=1
    )
    db_session.add_all([branch, revision])
    db_session.flush()
    with _as(project, member):
        authority.authorize_analysis(db_session, request, projection)
        before = authority.analysis_identity(db_session, projection)
    publish(db_session, request, identifiers, monkeypatch)
    statements = {
        "main": "UPDATE projects SET active_entity_graph_revision_id=:r WHERE id=:p",
        "branch": "UPDATE project_branches SET active_entity_graph_revision_id=:r WHERE id=:b",
        "membership": """
            INSERT INTO entity_graph_effective_memberships
                (id,tenant_id,revision_id,canonical_entity_id,member_entity_id,created_at,updated_at,membership_status)
            VALUES(gen_random_uuid(),:t,:r,:e,:e,now(),now(),'merged')
        """,
        "completion": """
            INSERT INTO entity_graph_effective_membership_completions
                (id,tenant_id,revision_id,membership_count,created_at,updated_at)
            VALUES(gen_random_uuid(),:t,:r,0,now(),now())
        """,
    }
    with owner_role(db_session):
        db_session.execute(
            text(statements[source]),
            {
                "p": project.id,
                "b": branch.id,
                "r": revision.id,
                "t": project.tenant_id,
                "e": identifiers[0],
            },
        )
    with _as(project, member):
        assert authority.analysis_identity(db_session, projection) != before
        assert authority.read_analysis(db_session, request.id, identifiers) is None
