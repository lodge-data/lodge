"""A facet sweep schedules only work that the refresh actor can complete."""

from sqlmodel import Session

from backend.core.ops.tasks.ontology.property_facet_summary_sweep import dirty_project_ids
from backend.models.knowledge.ontology_property_facet_summary import (
    POLICY_SCOPE_PUBLIC,
    POLICY_SCOPE_SENSITIVE,
    OntologyPropertyFacetSummary,
)
from backend.models.projects.projects import Project
from backend.tests.support.database_roles import owner_role


def test_legacy_public_facets_cannot_crowd_out_active_refreshes(
    db_session: Session, project: Project
) -> None:
    legacy_project = Project(
        name="Legacy facets", owner_id=project.owner_id, tenant_id=project.tenant_id
    )
    db_session.add(legacy_project)
    db_session.flush()
    with owner_role(db_session):
        db_session.add_all(
            [
                OntologyPropertyFacetSummary(
                    project_id=legacy_project.id,
                    tenant_id=project.tenant_id,
                    property_name=f"legacy_{i}",
                    value_type="string",
                    policy_scope=POLICY_SCOPE_PUBLIC,
                    dirty=True,
                )
                for i in range(2)
            ]
            + [
                OntologyPropertyFacetSummary(
                    project_id=project.id,
                    tenant_id=project.tenant_id,
                    property_name="active",
                    value_type="string",
                    policy_scope=POLICY_SCOPE_SENSITIVE,
                    dirty=True,
                )
            ]
        )
        db_session.flush()
        assert dirty_project_ids(db_session, limit=1) == [project.id]
        assert legacy_project.id not in dirty_project_ids(db_session)
