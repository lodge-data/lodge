"""Project moves preserve the governed data graph in the migrated schema."""

import uuid

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.models.projects.projects import Project
from backend.modules.projects.tenant_reassignment import reassign_project_tenant
from backend.tests.support.data_access import access_fixture as access_fixture
from backend.tests.support.data_access import make_access_fixture

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("classified", [False, True])
def test_owner_move_preserves_access_configuration(owner_engine, classified):
    source = make_access_fixture(owner_engine, vocabulary=classified)
    target = uuid.uuid4()
    try:
        with owner_engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO tenants(id,name,slug,display_name,status,settings_json,"
                    "created_at,updated_at) VALUES "
                    "(:id,'Destination',:slug,'Destination','active','{}',now(),now())"
                ),
                {"id": target, "slug": str(target)},
            )
        with Session(owner_engine) as session:
            reassign_project_tenant(session, project_id=source.project, target_tenant_id=target)
            assert session.get(Project, source.project).tenant_id == target
            for table in (
                "access_aggregate_disclosure_policies",
                "access_dimensions",
                "access_keys",
            ):
                assert not session.scalar(
                    text(
                        f"SELECT count(*) FROM {table} WHERE project_id=:p "
                        "AND tenant_id IS DISTINCT FROM :t"
                    ),
                    {"p": source.project, "t": target},
                )
            session.rollback()
    finally:
        with owner_engine.begin() as connection:
            connection.execute(
                text("DELETE FROM access_keys WHERE project_id=:p"), {"p": source.project}
            )
            connection.execute(
                text("DELETE FROM access_dimensions WHERE project_id=:p"), {"p": source.project}
            )
            connection.execute(text("DELETE FROM projects WHERE id=:p"), {"p": source.project})
            connection.execute(
                text("DELETE FROM users WHERE id=:id"), {"id": source.principal.principal_id}
            )
            connection.execute(text("DELETE FROM tenants WHERE id=:id"), {"id": target})


def test_runtime_cannot_establish_a_tenant_restamp(engine, owner_engine, access_fixture):
    from sqlalchemy.exc import DBAPIError

    with Session(engine) as session:
        with pytest.raises(DBAPIError):
            session.execute(
                text("SELECT lodge_begin_project_tenant_restamp(:p,:t)"),
                {"p": access_fixture.project, "t": uuid.uuid4()},
            )
        session.rollback()
    with owner_engine.connect() as connection:
        assert (
            connection.scalar(text("SELECT count(*) FROM lodge_private.project_tenant_restamps"))
            == 0
        )
