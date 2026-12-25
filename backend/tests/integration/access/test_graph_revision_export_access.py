"""Graph revision exports disclose membership snapshots only as current access allows."""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session

from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.identity_resolution import (
    EntityGraphRevision,
    EntityGraphRevisionMembership,
)
from backend.models.projects.projects import Project
from backend.modules.assets.types import AssetKind
from backend.modules.ontology.identity_resolution.revisions.revisions_query import (
    export_entity_graph_revision,
)
from backend.modules.permissions.data_access.property_values import set_rule_properties
from backend.tests.support.guest_access import (
    _requirement,
    define_dimension,
    grant_principal,
    owner_role,
    restrict_entity,
    restrict_operation,
)

pytestmark = pytest.mark.integration


def _entity(session: Session, project: Project, name: str) -> Entity:
    entity = Entity(
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type="Athlete",
        canonical_name=name,
        properties={"team": "red", "salary": 10},
    )
    session.add(entity)
    session.flush()
    return entity


def test_export_admits_memberships_by_current_record_field_and_operation_access(
    db_session: Session, project: Project, normal_user: User
) -> None:
    open_record = _entity(db_session, project, "Open")
    restricted = _entity(db_session, project, "Restricted")
    export_refused = _entity(db_session, project, "Export refused")
    field_refused = _entity(db_session, project, "Field refused")
    protected = _entity(db_session, project, "Protected salary")
    revision = EntityGraphRevision(
        project_id=project.id, tenant_id=project.tenant_id, revision_number=1
    )
    db_session.add(revision)
    db_session.flush()
    entities = [open_record, restricted, export_refused, field_refused, protected]
    for entity in entities:
        db_session.add(
            EntityGraphRevisionMembership(
                project_id=project.id,
                tenant_id=project.tenant_id,
                revision_id=revision.id,
                canonical_entity_id=entity.id,
                member_entity_id=entity.id,
                # Saved copies predate any later protection of their values.
                entity_snapshot={
                    "canonical_name": entity.canonical_name,
                    "properties": {"team": "red", "salary": 10},
                },
            )
        )
    db_session.flush()
    defined = define_dimension(db_session, project, "release", ["staff", "export", "payroll"])
    restrict_entity(db_session, defined, restricted.id, "staff")
    restrict_operation(db_session, defined, "entity", export_refused.id, "export", "export")
    restrict_operation(
        db_session, defined, "entity", field_refused.id, "export", "export", property_name="salary"
    )
    with owner_role(db_session):
        set_rule_properties(
            db_session,
            project.id,
            AssetKind.ENTITY,
            protected.id,
            uuid.uuid4(),
            {"salary": _requirement(defined, ("payroll",))},
        )
    reader = AccessPrincipal("user", str(normal_user.id), viewer_project_id=project.id)

    def exported(**kwargs: object) -> dict:
        with tenant_scope(project.tenant_id), principal_scope(reader):
            return export_entity_graph_revision(
                db_session, revision_id=revision.id, tenant_id=project.tenant_id, **kwargs
            )

    payload = exported()
    by_member = {row["member_entity_id"]: row["entity_snapshot"] for row in payload["memberships"]}
    assert set(by_member) == {str(open_record.id), str(field_refused.id), str(protected.id)}
    assert payload["membership_count"] == 3
    assert exported(include_memberships=False)["membership_count"] == 3
    assert by_member[str(open_record.id)]["properties"] == {"team": "red", "salary": 10}
    assert by_member[str(field_refused.id)]["properties"] == {"team": "red"}
    assert by_member[str(protected.id)]["properties"] == {}

    grant_principal(db_session, defined, reader, "staff", "export", "payroll")
    payload = exported()
    assert payload["membership_count"] == 5
    assert all(
        row["entity_snapshot"]["properties"] == {"team": "red", "salary": 10}
        for row in payload["memberships"]
    )
