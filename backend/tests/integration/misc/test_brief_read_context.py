"""Shared card inputs keep caller, transaction, branch and marking boundaries."""

import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.projects.projects import Project
from backend.modules.ontology.insights.brief_read import compute_entity_brief
from backend.modules.ontology.insights.read_context import brief_read_context
from backend.modules.permissions.disclosure import public_disclosure
from backend.tests.integration.ontology.test_entity_brief_window import _entity
from backend.tests.support.guest_access import define_dimension, restrict_operation

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def _reader_tenant(project: Project):
    with tenant_scope(project.tenant_id):
        yield


@pytest.fixture
def db_session(engine: Engine, owner_engine: Engine, monkeypatch):
    # The worker's source view is repeatable read. Keep the normal outer rollback.
    from backend.core.db import session as database

    connection = engine.connect().execution_options(isolation_level="REPEATABLE READ")
    outer = connection.begin()
    session = Session(bind=connection, join_transaction_mode="create_savepoint")
    monkeypatch.setattr(database, "_session_factory", lambda: Session(engine))
    from backend.core.middleware.principal_context import principal_scope
    from backend.tests.support.database_fixtures import FIXTURE_READER, ensure_fixture_reader

    ensure_fixture_reader(owner_engine)
    with principal_scope(FIXTURE_READER):
        try:
            yield session
        finally:
            session.close()
            if outer.is_active:
                outer.rollback()
            connection.close()


def _context(session, project, ids):
    session.connection().exec_driver_sql("SET TRANSACTION READ ONLY")
    return brief_read_context(
        session,
        project=project,
        entity_ids=ids,
    )


def _covers(context, session, project, ids, **kwargs):
    return context.covers(
        session,
        project,
        entity_ids=ids,
        **kwargs,
    )


@pytest.mark.parametrize("marked", [False, True])
def test_shared_context_preserves_complete_card_and_property_markings(
    db_session: Session, project: Project, marked: bool
) -> None:
    entity = _entity(db_session, project, "person", "Subject", score=40)
    db_session.commit()
    if marked:
        keys = define_dimension(db_session, project, "brief-score", ["staff"])
        restrict_operation(
            db_session, keys, "entity", entity.id, "embed", "staff", property_name="score"
        )
        db_session.commit()
    now = datetime.now(timezone.utc)
    args = dict(
        entity=entity,
        project=project,
        score_property="score",
        signal_days=7,
        now=now,
        include_nearby=True,
    )
    with public_disclosure():
        expected = compute_entity_brief(
            db_session,
            **args,
        )
        context = _context(db_session, project, [entity.id])
        assert context is not None
        assert _covers(context, db_session, project, [entity.id])
        assert compute_entity_brief(db_session, **args, read_context=context) == expected
    if marked:
        assert expected["score"] is None


@pytest.mark.parametrize(
    "change",
    [
        "user",
        "principal_kind",
        "project",
        "tenant",
        "branch",
        "ambient_tenant",
        "disclosure",
        "ids",
        "session",
        "transaction",
        "flush",
        "driver_write",
        "unclassified_sql",
    ],
)
def test_shared_context_is_not_reused_outside_its_governed_view(
    db_session: Session, project: Project, engine: Engine, change: str
) -> None:
    entity = _entity(db_session, project, "person", "Subject")
    db_session.commit()
    entity_id = entity.id
    context = _context(db_session, project, [entity_id])
    assert context is not None and _covers(context, db_session, project, [entity_id])
    kwargs = {}
    if change in {"user", "principal_kind"}:
        from backend.core.middleware.principal_context import AccessPrincipal, principal_scope

        with principal_scope(
            AccessPrincipal("user" if change == "user" else "service_account", str(uuid.uuid4()))
        ):
            assert not _covers(context, db_session, project, [entity_id])
        return
    elif change == "project":
        project = project.model_copy(update={"id": uuid.uuid4()})
    elif change == "tenant":
        project = project.model_copy(update={"tenant_id": uuid.uuid4()})
    elif change == "branch":
        with selected_branch_scope(uuid.uuid4()):
            assert not _covers(context, db_session, project, [entity_id])
        return
    elif change == "ambient_tenant":
        from backend.core.middleware.tenant_context import tenant_scope

        with tenant_scope(uuid.uuid4()):
            assert not _covers(context, db_session, project, [entity_id])
        return
    elif change == "disclosure":
        with public_disclosure():
            assert not _covers(context, db_session, project, [entity_id])
        return
    elif change == "ids":
        entity_id = uuid.uuid4()
    elif change == "session":
        with Session(engine) as other:
            assert not _covers(context, other, project, [entity_id])
        return
    elif change == "transaction":
        db_session.rollback()
    elif change == "flush":
        entity.canonical_name = "Updated"
        db_session.add(entity)
        with pytest.raises(DBAPIError, match="read-only"):
            db_session.flush()
    elif change == "driver_write":
        with pytest.raises(DBAPIError, match="read-only"):
            db_session.connection().exec_driver_sql(
                "UPDATE entities SET canonical_name='Updated' WHERE id=%(id)s", {"id": entity_id}
            )
    elif change == "unclassified_sql":
        db_session.connection().exec_driver_sql("SHOW transaction_isolation")
    assert not _covers(context, db_session, project, [entity_id], **kwargs)


def test_large_input_set_uses_complete_ordinary_reads(
    db_session: Session, project: Project, monkeypatch
):
    from backend.modules.ontology.insights import read_context

    entities = [_entity(db_session, project, "person", f"Subject {i}") for i in range(2)]
    db_session.commit()
    ids = [entity.id for entity in entities]
    monkeypatch.setattr(read_context, "MAX_CONTEXT_ENTITIES", 1)
    assert _context(db_session, project, ids) is None


def test_readonly_selects_preserve_the_shared_view(db_session: Session, project: Project) -> None:
    entity = _entity(db_session, project, "person", "Subject")
    db_session.commit()
    entity_id = entity.id
    context = _context(db_session, project, [entity_id])
    assert context is not None
    db_session.connection().exec_driver_sql("SELECT 1")
    assert _covers(context, db_session, project, [entity_id])


def test_writable_repeatable_read_does_not_share_permission_inputs(
    db_session: Session, project: Project
) -> None:
    entity = _entity(db_session, project, "person", "Subject")
    db_session.commit()
    assert (
        brief_read_context(
            db_session,
            project=project,
            entity_ids=[entity.id],
        )
        is None
    )


def test_card_call_site_rechecks_disclosure_before_reusing_private_inputs(
    db_session: Session, project: Project
) -> None:
    entity = _entity(db_session, project, "person", "Subject", score=40)
    db_session.commit()
    keys = define_dimension(db_session, project, "brief-score", ["staff"])
    restrict_operation(
        db_session, keys, "entity", entity.id, "embed", "staff", property_name="score"
    )
    db_session.commit()
    context = _context(db_session, project, [entity.id])
    assert context is not None
    args = dict(
        entity=entity,
        project=project,
        score_property="score",
        signal_days=7,
        now=datetime.now(timezone.utc),
        include_nearby=True,
    )
    assert compute_entity_brief(db_session, **args, read_context=context)["score"]
    with public_disclosure():
        actual = compute_entity_brief(db_session, **args, read_context=context)
        expected = compute_entity_brief(
            db_session,
            **args,
        )
    assert actual == expected
    assert actual["score"] is None
