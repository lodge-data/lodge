"""Related-page caching remains safe during a rolling schema upgrade."""

import pytest

from backend.tests.integration.tabular.test_read_cache_related_page import computations as computations

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def test_related_page_survives_pre_activation_schema(
    admin_client, db_session, owner_engine, project, computations
):
    """A new API can serve uncached pages while migration 0835 is still pending."""
    from sqlalchemy import text

    from backend.tests.integration.tabular.test_read_cache_open_page import (
        _policy_commit_boundary,
        _private_document,
    )
    from backend.tests.integration.tabular.test_read_cache_related_page import _names, _params
    from backend.tests.integration.ontology.test_related_entity_scan import _seed
    from backend.tests.support.read_cache import commit_boundary

    men, _ = _seed(db_session, project)
    _private_document(db_session, project)
    db_session.commit()
    commit_boundary(db_session)
    _policy_commit_boundary(db_session)
    with owner_engine.begin() as connection:
        connection.execute(
            text(
                "ALTER FUNCTION public.lodge_open_related_entity_page_fence(uuid) "
                "RENAME TO lodge_open_related_entity_page_fence_hidden"
            )
        )
    try:
        first = admin_client.get("/api/ontology/entities/page", params=_params(project))
        second = admin_client.get("/api/ontology/entities/page", params=_params(project))
        assert first.status_code == second.status_code == 200
        assert _names(first) == _names(second) == men
        assert "etag" not in first.headers and "etag" not in second.headers
        assert computations == [1, 1]
    finally:
        with owner_engine.begin() as connection:
            connection.execute(
                text(
                    "ALTER FUNCTION public.lodge_open_related_entity_page_fence_hidden(uuid) "
                    "RENAME TO lodge_open_related_entity_page_fence"
                )
            )


def test_related_fence_probe_works_as_app_role(owner_engine):
    import uuid

    from sqlalchemy import text
    from sqlmodel import Session

    from backend.modules.permissions.data_access.caller_dependence import open_related_page_fence

    with Session(owner_engine) as session:
        session.execute(text("SET LOCAL ROLE lodge_app"))
        assert open_related_page_fence(session, uuid.uuid4()) is None


def test_related_fence_recovers_if_function_disappears_during_probe(owner_engine):
    import uuid

    from sqlalchemy import event, text
    from sqlmodel import Session

    from backend.modules.permissions.data_access.caller_dependence import open_related_page_fence

    with Session(owner_engine) as session:
        connection = session.connection()
        renamed = False

        def remove_during_probe(_connection, cursor, statement, _params, _context, _many):
            nonlocal renamed
            if statement.startswith("SELECT public.lodge_open_related_entity_page_fence("):
                cursor.execute(
                    "ALTER FUNCTION public.lodge_open_related_entity_page_fence(uuid) "
                    "RENAME TO lodge_open_related_entity_page_fence_hidden"
                )
                renamed = True

        event.listen(connection, "before_cursor_execute", remove_during_probe)
        try:
            assert open_related_page_fence(session, uuid.uuid4()) is None
            assert renamed
            assert session.scalar(text("SELECT 1")) == 1
        finally:
            event.remove(connection, "before_cursor_execute", remove_during_probe)
