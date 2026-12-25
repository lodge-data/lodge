"""Model and export admission apply independently from human read admission."""

from __future__ import annotations

import pytest
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.modules.ontology.record_rendering import render_entity
from backend.tests.integration.access.test_operation_runs_access import _as
from backend.tests.integration.access.test_operation_runs_access import member as member
from backend.tests.support.guest_access import define_dimension, grant_principal, restrict_operation
from backend.tests.unit.access.test_marking_write_protection import _entity

pytestmark = pytest.mark.unit


@pytest.mark.parametrize("operation", ["agent", "export"])
@pytest.mark.parametrize("whole_record", [False, True])
def test_operation_restriction_leaves_human_read_open_and_requires_its_own_grant(
    db_session: Session, project: Project, member: User, operation: str, whole_record: bool
) -> None:
    entity = _entity(db_session, project, address="12 Elm St", city="Madison")
    keys = define_dimension(db_session, project, "release", ["cleared"])
    restrict_operation(
        db_session,
        keys,
        "entity",
        entity.id,
        operation,
        "cleared",
        property_name=None if whole_record else "address",
    )
    with _as(project, member) as principal:
        assert render_entity(db_session, entity)["properties"]["address"] == "12 Elm St"
        refused = render_entity(db_session, entity, operation=operation)
        if whole_record:
            assert refused is None
        else:
            assert refused["properties"] == {"city": "Madison"}
        other_operation = "export" if operation == "agent" else "agent"
        assert (
            render_entity(db_session, entity, operation=other_operation)["properties"]["address"]
            == "12 Elm St"
        )
        grant_principal(db_session, keys, principal, "cleared")
        assert (
            render_entity(db_session, entity, operation=operation)["properties"]["address"]
            == "12 Elm St"
        )
