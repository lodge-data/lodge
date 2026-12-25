"""Waiting configuration writes cannot retain a person's old administrator facts."""

import pytest
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.tests.api.modeling.test_model_configuration_concurrency import (
    _edit_while_configuration_write_waits,
    _snapshot,
)
from backend.tests.api.modeling.test_model_configuration_concurrency import model_case as model_case
from backend.tests.support.http_fixtures import _token_for

pytestmark = pytest.mark.integration


@pytest.mark.parametrize(
    ("field", "value"), [("is_active", False), ("is_admin", False), ("force_password_change", True)]
)
def test_waiting_admin_write_rechecks_current_person_with_retained_viewer_access(
    model_case, field, value
):
    case = model_case
    with Session(case.owner_engine) as owner:
        person = owner.get(User, case.owner_user_id)
        person.tenant_id = None
        person.is_admin = True
        project = owner.get(Project, case.project_id)
        project.owner_id = case.other_user_id
        owner.add_all([person, project])
        owner.commit()
        owner.refresh(person)
        case.client.headers["Authorization"] = "Bearer " + _token_for(person)
    before = _snapshot(case)

    def revoke(owner, _model):
        person = owner.get(User, case.owner_user_id)
        setattr(person, field, value)
        owner.add(person)

    response = _edit_while_configuration_write_waits(case, revoke)
    assert response.status_code in {401, 403, 404}, response.text
    assert _snapshot(case) == before
