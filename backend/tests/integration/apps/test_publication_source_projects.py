"""Postgres admits a published app's source projects only while every condition holds.

Each read is a bare statement with no project filter, issued as the runtime role
under a principal that names the publication in ``lodge.viewer_publication_id``,
so each assertion is the database policy and not an application check. The
publisher holds read on one source project; a second project the publisher
cannot read, a source of another tenant and a project nobody declared give the
negative cases.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlmodel import Session

from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.modules.public_apps.sources import approved_source_projects
from backend.tests.support.project_read_world import (
    ProjectReadWorld,
    add_member,
    project_read_world,
    rows_seen,
)
from backend.tests.support.publication_sources import App, declare, published_app

pytestmark = pytest.mark.integration

ALL_ENTITIES = "SELECT id FROM entities"


@pytest.fixture
def world(owner_engine: Engine) -> Iterator[ProjectReadWorld]:
    with project_read_world(owner_engine) as built:
        yield built


@pytest.fixture(params=["hosted", "external"])
def app(owner_engine: Engine, world: ProjectReadWorld, request) -> Iterator[App]:
    """Every test runs for a hosted publication and for an external app registration."""
    with published_app(owner_engine, world, request.param) as made:
        yield made


@pytest.fixture
def hosted_app(owner_engine: Engine, world: ProjectReadWorld) -> Iterator[App]:
    """View-as sessions are for hosted apps only."""
    with published_app(owner_engine, world, "hosted") as made:
        yield made


def _viewer(
    a: App, *, kind: str = "public_app", project: uuid.UUID | None = None, named: bool = True
) -> AccessPrincipal:
    return AccessPrincipal(
        kind,  # type: ignore[arg-type]
        f"public-app:{a.publication}",
        viewer_project_id=project or a.home,
        viewer_publication_id=a.publication if named else None,
    )


def _read(engine: Engine, w: ProjectReadWorld, principal: AccessPrincipal) -> set[uuid.UUID]:
    return rows_seen(engine, principal, w.tenant, ALL_ENTITIES)


def test_a_viewer_reads_the_records_of_an_approved_source(
    engine: Engine, owner_engine: Engine, world: ProjectReadWorld, app: App
) -> None:
    declare(owner_engine, world, app, app.source)
    for kind in ("public_app", "guest", "user"):
        seen = _read(engine, world, _viewer(app, kind=kind))
        assert app.rows[app.source] in seen and app.rows[app.home] in seen, kind
        # Nothing beyond the app's own project and its one approved source.
        assert not seen & {app.rows[app.unreadable], app.rows[app.undeclared]}, kind


@pytest.mark.parametrize("status", ["pending", "revoked"])
def test_a_source_that_is_not_approved_reads_nothing(
    engine: Engine, owner_engine: Engine, world: ProjectReadWorld, app: App, status: str
) -> None:
    declare(owner_engine, world, app, app.source, status)
    seen = _read(engine, world, _viewer(app))
    assert seen == {app.rows[app.home]}


def test_a_project_nobody_declared_reads_nothing(
    engine: Engine, owner_engine: Engine, world: ProjectReadWorld, app: App
) -> None:
    declare(owner_engine, world, app, app.source)
    seen = _read(engine, world, _viewer(app))
    assert app.rows[app.unreadable] not in seen and app.rows[app.undeclared] not in seen


def test_a_source_the_publisher_cannot_read_reads_nothing(
    engine: Engine, owner_engine: Engine, world: ProjectReadWorld, app: App
) -> None:
    # Approved by its owners, but the publisher never read it.
    declare(owner_engine, world, app, app.unreadable)
    assert _read(engine, world, _viewer(app)) == {app.rows[app.home]}


def test_a_source_of_another_tenant_reads_nothing(
    engine: Engine, owner_engine: Engine, world: ProjectReadWorld, app: App
) -> None:
    with owner_engine.begin() as connection:
        add_member(connection, app.foreign, app.publisher, world.viewer_role, world.other_tenant)
    declare(owner_engine, world, app, app.foreign)
    assert _read(engine, world, _viewer(app)) == {app.rows[app.home]}
    # And not as a row of the other tenant either.
    assert (
        rows_seen(engine, _viewer(app), world.other_tenant, ALL_ENTITIES) & {app.rows[app.foreign]}
        == set()
    )


def test_a_row_whose_own_tenant_disagrees_reads_nothing(
    engine: Engine, owner_engine: Engine, world: ProjectReadWorld, app: App
) -> None:
    declare(owner_engine, world, app, app.source, tenant=world.other_tenant)
    assert _read(engine, world, _viewer(app)) == {app.rows[app.home]}


def test_losing_read_on_the_source_ends_the_reads_at_once(
    engine: Engine, owner_engine: Engine, world: ProjectReadWorld, app: App
) -> None:
    declare(owner_engine, world, app, app.source)
    assert app.rows[app.source] in _read(engine, world, _viewer(app))
    with owner_engine.begin() as connection:
        connection.execute(
            text("DELETE FROM project_members WHERE project_id = :p AND user_id = :u"),
            {"p": app.source, "u": app.publisher},
        )
    assert _read(engine, world, _viewer(app)) == {app.rows[app.home]}
    with owner_engine.begin() as connection:
        add_member(connection, app.source, app.publisher, world.viewer_role, world.tenant)
    assert app.rows[app.source] in _read(engine, world, _viewer(app))


def test_a_deactivated_publisher_ends_the_reads(
    engine: Engine, owner_engine: Engine, world: ProjectReadWorld, app: App
) -> None:
    declare(owner_engine, world, app, app.source)
    with owner_engine.begin() as connection:
        connection.execute(
            text("UPDATE users SET is_active = false WHERE id = :u"), {"u": app.publisher}
        )
    assert _read(engine, world, _viewer(app)) == {app.rows[app.home]}


def test_revoking_the_approval_ends_the_reads_on_the_next_statement(
    engine: Engine, owner_engine: Engine, world: ProjectReadWorld, app: App
) -> None:
    row = declare(owner_engine, world, app, app.source)
    assert app.rows[app.source] in _read(engine, world, _viewer(app))
    with owner_engine.begin() as connection:
        connection.execute(
            text(
                "UPDATE publication_source_projects SET status = 'revoked', approved_at = NULL, "
                "revoked_at = now() WHERE id = :id"
            ),
            {"id": row},
        )
    assert _read(engine, world, _viewer(app)) == {app.rows[app.home]}


def test_an_unpublished_or_archived_app_reads_no_source(
    engine: Engine, owner_engine: Engine, world: ProjectReadWorld, app: App
) -> None:
    declare(owner_engine, world, app, app.source)
    table = "public_app_publications" if app.kind == "hosted" else "external_apps"
    with owner_engine.begin() as connection:
        connection.execute(
            text(f"UPDATE {table} SET revoked_at = now() WHERE id = :id"), {"id": app.publication}
        )
    assert app.rows[app.source] not in _read(engine, world, _viewer(app))
    with owner_engine.begin() as connection:
        connection.execute(
            text(f"UPDATE {table} SET revoked_at = NULL WHERE id = :id"), {"id": app.publication}
        )
    assert app.rows[app.source] in _read(engine, world, _viewer(app))
    if app.kind == "hosted":
        with owner_engine.begin() as connection:
            connection.execute(
                text("UPDATE app_workspaces SET archived_at = now() WHERE id = :id"),
                {"id": app.workspace},
            )
        assert app.rows[app.source] not in _read(engine, world, _viewer(app))


def test_the_stamp_must_be_the_publications_own(
    engine: Engine, owner_engine: Engine, world: ProjectReadWorld, app: App
) -> None:
    declare(owner_engine, world, app, app.source)
    # No publication named: the source is not reachable from the project alone.
    assert app.rows[app.source] not in _read(engine, world, _viewer(app, named=False))
    # A publication of project C named beside a different viewer project reads no source.
    assert app.rows[app.source] not in _read(engine, world, _viewer(app, project=app.unreadable))
    # A publication id that is no publication.
    stray = AccessPrincipal(
        "public_app", "x", viewer_project_id=app.home, viewer_publication_id=uuid.uuid4()
    )
    assert _read(engine, world, stray) == {app.rows[app.home]}


def test_a_service_account_cannot_reach_a_source_by_naming_the_publication(
    engine: Engine, owner_engine: Engine, world: ProjectReadWorld, app: App
) -> None:
    declare(owner_engine, world, app, app.source)
    assert app.rows[app.source] not in _read(engine, world, _viewer(app, kind="service_account"))


def test_a_person_reading_as_themselves_is_unchanged(
    engine: Engine, owner_engine: Engine, world: ProjectReadWorld, app: App
) -> None:
    declare(owner_engine, world, app, app.source)
    stranger = AccessPrincipal("user", str(world.stranger))
    assert _read(engine, world, stranger) & set(app.rows.values()) == set()


def test_the_source_function_is_not_callable_by_the_public(
    owner_engine: Engine, engine: Engine
) -> None:
    with owner_engine.connect() as connection:
        grantees = connection.execute(
            text(
                "SELECT (aclexplode(proacl)).grantee::regrole::text FROM pg_proc "
                "WHERE oid = 'public.lodge_viewer_source_projects()'::regprocedure"
            )
        ).scalars()
        names = set(grantees)
        config = connection.execute(
            text(
                "SELECT prosecdef, provolatile, proconfig FROM pg_proc "
                "WHERE oid = 'public.lodge_viewer_source_projects()'::regprocedure"
            )
        ).one()
    assert "-" not in names and "public" not in {n.lower() for n in names}
    assert config.prosecdef and config.provolatile == "s"
    assert any(item.startswith("search_path=") for item in config.proconfig)


def test_the_application_asks_the_same_function(
    engine: Engine, owner_engine: Engine, world: ProjectReadWorld, app: App
) -> None:
    declare(owner_engine, world, app, app.source)
    declare(owner_engine, world, app, app.unreadable, "pending")
    with Session(engine) as session:
        assert approved_source_projects(
            session, publication_id=app.publication, project_id=app.home, tenant_id=world.tenant
        ) == (app.source,)
        session.rollback()
    with Session(engine) as session, tenant_scope(world.tenant), principal_scope(None):
        assert (
            approved_source_projects(
                session, publication_id=uuid.uuid4(), project_id=app.home, tenant_id=world.tenant
            )
            == ()
        )
        session.rollback()


def _session_row(a: App, w: ProjectReadWorld, kind: str) -> Any:
    from backend.models.access.view_as import AccessViewSession

    return AccessViewSession(
        id=uuid.uuid4(),
        tenant_id=w.tenant,
        project_id=a.home,
        admin_user_id=w.admin,
        label="A guest of the app",
        subject_kind=kind,
        subject_id=str(uuid.uuid4()) if kind == "guest" else None,
        publication_id=a.publication,
    )


@pytest.mark.parametrize("kind", ["guest", "hypothetical_guest"])
def test_a_view_as_session_of_an_app_sees_what_its_viewers_see(
    engine: Engine, owner_engine: Engine, world: ProjectReadWorld, hosted_app: App, kind: str
) -> None:
    app = hosted_app
    from backend.modules.permissions.view_as.principals import viewed_principal

    declare(owner_engine, world, app, app.source)
    declare(owner_engine, world, app, app.unreadable, "pending")
    row = _session_row(app, world, kind)
    with Session(engine) as session, tenant_scope(world.tenant):
        viewed = viewed_principal(session, row)
        session.rollback()
    assert viewed is not None
    assert viewed.user.granted_project_ids == [app.home, app.source]
    assert viewed.database.viewer_project_id == app.home
    assert viewed.database.viewer_publication_id == app.publication
    seen = _read(engine, world, viewed.database)
    assert seen == {app.rows[app.home], app.rows[app.source]}
    # The same records an anonymous visitor of the app reads.
    assert seen == _read(engine, world, _viewer(app))


def test_a_view_as_session_with_no_app_names_no_publication(
    engine: Engine, owner_engine: Engine, world: ProjectReadWorld, hosted_app: App
) -> None:
    app = hosted_app
    from backend.modules.permissions.view_as.principals import viewed_principal

    declare(owner_engine, world, app, app.source)
    row = _session_row(app, world, "hypothetical_member")
    row.publication_id = None
    row.role_id = world.viewer_role
    with Session(engine) as session, tenant_scope(world.tenant):
        viewed = viewed_principal(session, row)
        session.rollback()
    assert viewed is not None
    assert viewed.user.granted_project_ids == [app.home]
    assert viewed.database.viewer_publication_id is None
    assert _read(engine, world, viewed.database) == {app.rows[app.home]}
