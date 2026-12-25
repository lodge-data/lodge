"""Every public write route stays correct when it targets a Main record on a branch.

A branch is a real checkout: a write to an inherited Main record must fork it
into the branch (first edit), reuse that fork (second edit), and leave Main
untouched. A route that is Main-only by design must refuse with a clear 4xx.
None of them may answer 500, which is what the branch mutation guard turns
into when a route assigns a Main row in place.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.tests.support.branch_main_writes import BranchWriteCase, new_branch
from backend.tests.support.branch_main_writes_apps import APP_CASES
from backend.tests.support.branch_main_writes_creates import CREATE_CASES
from backend.tests.support.branch_main_writes_deletes import DELETE_CASES
from backend.tests.support.branch_main_writes_ontology import ONTOLOGY_CASES
from backend.tests.support.branch_main_writes_operations import OPERATION_CASES
from backend.tests.support.branch_main_writes_resolution import RESOLUTION_CASES
from backend.tests.support.branch_main_writes_schema import SCHEMA_CASES
from backend.tests.support.branch_main_writes_tabular import TABULAR_CASES
from backend.tests.support.isolated_reader_fixtures import (
    db_session as db_session,
)
from backend.tests.support.isolated_reader_fixtures import (
    engine as engine,
)
from backend.tests.support.isolated_reader_fixtures import (
    owner_engine as owner_engine,
)
from backend.tests.support.isolated_reader_fixtures import (
    reader_database_template as reader_database_template,
)
from backend.tests.support.isolated_reader_fixtures import (
    reader_database_url as reader_database_url,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]

CASES: list[BranchWriteCase] = [
    *ONTOLOGY_CASES,
    *SCHEMA_CASES,
    *OPERATION_CASES,
    *TABULAR_CASES,
    *RESOLUTION_CASES,
    *CREATE_CASES,
    *APP_CASES,
    *DELETE_CASES,
]


@pytest.mark.parametrize("case", CASES, ids=[case.route for case in CASES])
def test_branch_write_against_a_main_record(
    case: BranchWriteCase,
    admin_client: TestClient,
    db_session: Session,
    admin_user: User,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    if case.prepare is not None:
        case.prepare(monkeypatch)
    context = case.seed(db_session, project, admin_user)
    branch = new_branch(db_session, project)
    headers = {"X-Lodge-Branch-Id": str(branch.id)}
    context["branch_id"] = branch.id

    for attempt in (1, 2):
        method, url, body = case.request(context, attempt)
        response = admin_client.request(method, url, json=body, headers=headers)
        label = f"{case.route} attempt {attempt}: {response.status_code} {response.text[:500]}"
        assert response.status_code < 500, label
        if case.main_only_status is not None:
            assert response.status_code == case.main_only_status, label
            assert "Main" in response.json().get("detail", ""), label
        elif attempt == 2 and case.repeat_statuses is not None:
            assert response.status_code in case.repeat_statuses, label
        else:
            assert response.status_code in case.ok_statuses, label
        context[f"response_{attempt}"] = (
            response.json() if response.content and response.status_code != 204 else None
        )

    case.verify_main(db_session, context)
