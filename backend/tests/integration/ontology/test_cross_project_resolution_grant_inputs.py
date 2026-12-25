"""Branch resolution uses the initiating person's authority for grant-driving links."""

import pytest
from sqlalchemy.engine import Engine
from sqlmodel import Session

from backend.models.projects.projects import Project
from backend.tests.integration.ontology.test_cross_project_resolution import (
    _SOURCE_CAPS,
    LINK,
    _member,
    _run,
)
from backend.tests.integration.ontology.test_cross_project_resolution import (
    _skip_post_commit_vacuum as _skip_post_commit_vacuum,
)
from backend.tests.integration.ontology.test_cross_project_resolution import (
    pair as pair,
)
from backend.tests.integration.ontology.test_cross_project_resolution_restricted import (
    db_session as db_session,
)


def govern_links_by_grant(owner_engine: Engine, project: Project) -> None:
    """An enabled grant rule that reads through the link type, so every link is guarded."""

    from types import SimpleNamespace

    from backend.modules.permissions.data_access.authority import Actor
    from backend.modules.permissions.data_access.rule_store import create_rule
    from backend.modules.permissions.data_access.rules import (
        FieldValues,
        GrantRule,
        GrantScope,
        PrincipalSelector,
        RelatedValues,
        RelationshipStep,
    )
    from backend.tests.integration.access.test_project_read_access import _define_scope

    world = SimpleNamespace(tenant=project.tenant_id, project_a=project.id)
    dimension, _ = _define_scope(owner_engine, world, "signed")
    with Session(owner_engine) as writer:
        create_rule(
            writer,
            project.id,
            Actor(project.owner_id, administrator=True),
            name="Visibility through linked coaches",
            rule=GrantRule(
                selector=PrincipalSelector(source="linked_entity"),
                scopes=(
                    GrantScope(
                        dimension_id=dimension,
                        values=RelatedValues(
                            path=(RelationshipStep(relationship_type=LINK, direction="outgoing"),),
                            value=FieldValues(path=("properties", "status")),
                        ),
                    ),
                ),
            ),
        )
        writer.commit()


@pytest.mark.parametrize("can_manage_grants", [True, False])
def test_branch_worker_uses_initiator_authority_for_grant_watched_links(
    db_session, owner_engine, pair, session_factory, can_manage_grants
):
    from sqlalchemy.exc import DBAPIError

    from backend.core.ontology.branch_scope import selected_branch_scope
    from backend.tests.integration.ontology.test_cross_project_resolution import _execute, _links
    from backend.tests.support.branch_main_writes import new_branch

    project = pair.project
    db_session.commit()
    govern_links_by_grant(owner_engine, project)
    actor = (
        project.owner_id
        if can_manage_grants
        else _member(db_session, (project, _SOURCE_CAPS), (pair.hub, ["ontology.data.read"]))
    )
    with selected_branch_scope(new_branch(db_session, project).id):
        queued = _run(db_session, pair, actor=actor)
        if not can_manage_grants:
            with pytest.raises(DBAPIError) as denied:
                _execute(db_session, queued, session_factory)
            assert denied.value.orig.pgcode == "42501"
            assert _links(db_session) == set()
            return
        run = _execute(db_session, queued, session_factory)
        assert run.status == "completed", run.error_text
        assert run.counts["links_created"] == 2
