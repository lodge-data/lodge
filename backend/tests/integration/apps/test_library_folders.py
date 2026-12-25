"""Folders place every asset once, carry their requirement, and move, trash and restore."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.auth.base import AuthUser
from backend.core.middleware.library_context import library_folder_scope
from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.documents.documents import Document
from backend.modules.library import operations as library
from backend.modules.library.operations import FOLDER, ItemRef, LibraryError
from backend.modules.permissions.data_access.store import replace_principal_grants
from backend.tests.support.data_access import AccessFixture
from backend.tests.support.data_access import access_fixture as access_fixture


def _scopes(f: AccessFixture, *keys: uuid.UUID) -> list[dict]:
    return [{"dimension_id": str(f.dimension), "acceptable_keys": [str(k) for k in keys]}]


def _document(session: Session, f: AccessFixture, title: str = "doc") -> uuid.UUID:
    document = Document(
        project_id=f.project, tenant_id=f.tenant, title=title, source_path=f"/{uuid.uuid4()}"
    )
    session.add(document)
    session.commit()
    return document.id


def _folder_of(session: Session, f: AccessFixture, doc: uuid.UUID) -> uuid.UUID:
    return session.execute(
        text(
            "SELECT folder_id FROM asset_folder_placements "
            "WHERE project_id = :p AND asset_kind = 'document' AND logical_asset_id = :d"
        ),
        {"p": f.project, "d": doc},
    ).scalar_one()


def _requirement(session: Session, doc: uuid.UUID):
    return session.execute(
        text(
            "SELECT t.scope_requirements, t.markings FROM documents d "
            "LEFT JOIN access_tuples t ON t.id = d.access_tuple_id WHERE d.id = :d"
        ),
        {"d": doc},
    ).one()


def test_new_assets_land_in_the_root_and_follow_the_folder_they_move_to(
    owner_engine: Engine, access_fixture: AccessFixture
) -> None:
    f = access_fixture
    with tenant_scope(f.tenant), Session(owner_engine) as session:
        doc = _document(session, f)
        root = library.project_root(session, f.project)
        assert _folder_of(session, f, doc) == root
        assert _requirement(session, doc) == (None, None)

        hr = library.create_folder(session, f.project, None, "HR")
        library.set_folder_access(
            session, f.project, hr, scopes=_scopes(f, f.first), markings=[f.marking]
        )
        result = library.move_items(session, f.project, [ItemRef("document", doc)], hr)
        session.commit()
        assert result.access_changed_count == 1
        scopes, markings = _requirement(session, doc)
        assert scopes[0]["acceptable_keys"] == [str(f.first)]
        assert markings == [f.marking]

        back = library.move_items(session, f.project, [ItemRef("document", doc)], root)
        session.commit()
        assert back.access_changed_count == 1
        assert _requirement(session, doc) == (None, None)


def test_a_preview_reports_the_change_and_leaves_everything_as_it_was(
    owner_engine: Engine, access_fixture: AccessFixture
) -> None:
    f = access_fixture
    with tenant_scope(f.tenant), Session(owner_engine) as session:
        doc = _document(session, f)
        hr = library.create_folder(session, f.project, None, "HR")
        library.set_folder_access(session, f.project, hr, scopes=[], markings=[f.marking])
        session.commit()
        preview = library.move_items(
            session, f.project, [ItemRef("document", doc)], hr, dry_run=True
        )
        assert preview.access_changed_count == 1
        assert preview.transitions[0].to_markings == [f.marking]
        assert _folder_of(session, f, doc) == library.project_root(session, f.project)
        assert _requirement(session, doc) == (None, None)


def test_markings_accumulate_and_the_nearest_scope_wins(
    owner_engine: Engine, access_fixture: AccessFixture
) -> None:
    f = access_fixture
    with tenant_scope(f.tenant), Session(owner_engine) as session:
        site = library.create_folder(session, f.project, None, "Toledo")
        library.set_folder_access(
            session, f.project, site, scopes=_scopes(f, f.first), markings=[f.marking]
        )
        quality = library.create_folder(session, f.project, site, "Quality")
        library.set_folder_access(
            session, f.project, quality, scopes=_scopes(f, f.second), markings=[]
        )
        doc = _document(session, f)
        library.move_items(session, f.project, [ItemRef("document", doc)], quality)
        session.commit()
        scopes, markings = _requirement(session, doc)
        assert [s["acceptable_keys"] for s in scopes] == [[str(f.second)]]
        assert markings == [f.marking]

        library.set_folder_access(session, f.project, quality, scopes=[], markings=[])
        session.commit()
        scopes, markings = _requirement(session, doc)
        assert [s["acceptable_keys"] for s in scopes] == [[str(f.first)]]
        assert markings == [f.marking]


def test_moving_a_folder_recomputes_everything_below_it(
    owner_engine: Engine, access_fixture: AccessFixture
) -> None:
    f = access_fixture
    with tenant_scope(f.tenant), Session(owner_engine) as session:
        secret = library.create_folder(session, f.project, None, "Secret")
        library.set_folder_access(session, f.project, secret, scopes=[], markings=[f.marking])
        inner = library.create_folder(session, f.project, None, "Inner")
        doc = _document(session, f)
        library.move_items(session, f.project, [ItemRef("document", doc)], inner)
        assert _requirement(session, doc) == (None, None)
        moved = library.move_items(session, f.project, [ItemRef(FOLDER, inner)], secret)
        session.commit()
        assert moved.access_changed_count == 1
        assert _requirement(session, doc)[1] == [f.marking]
        with pytest.raises(LibraryError) as refused:
            library.move_items(session, f.project, [ItemRef(FOLDER, secret)], inner)
        assert refused.value.status_code == 409


def test_trash_hides_and_restore_returns_items_to_their_folder(
    owner_engine: Engine, access_fixture: AccessFixture
) -> None:
    f = access_fixture
    with tenant_scope(f.tenant), Session(owner_engine) as session:
        folder = library.create_folder(session, f.project, None, "Reports")
        doc = _document(session, f)
        library.move_items(session, f.project, [ItemRef("document", doc)], folder)
        trashed = library.trash_items(session, f.project, [ItemRef(FOLDER, folder)])
        session.commit()
        archived = session.execute(
            text("SELECT archived_at FROM documents WHERE id = :d"), {"d": doc}
        ).scalar_one()
        assert archived is not None
        library.restore_trash(session, f.project, [trashed[0].trash_id])
        session.commit()
        assert (
            session.execute(
                text("SELECT archived_at FROM documents WHERE id = :d"), {"d": doc}
            ).scalar_one()
            is None
        )
        assert _folder_of(session, f, doc) == folder


def test_archiving_an_asset_anywhere_puts_it_in_the_library_trash(
    owner_engine: Engine, access_fixture: AccessFixture
) -> None:
    f = access_fixture
    with tenant_scope(f.tenant), Session(owner_engine) as session:
        doc = _document(session, f)
        session.execute(text("UPDATE documents SET archived_at = now() WHERE id = :d"), {"d": doc})
        session.commit()
        state = session.execute(
            text(
                "SELECT trashed_at IS NOT NULL, trash_root FROM asset_folder_placements "
                "WHERE logical_asset_id = :d"
            ),
            {"d": doc},
        ).one()
        assert state == (True, True)
        session.execute(text("UPDATE documents SET archived_at = NULL WHERE id = :d"), {"d": doc})
        session.commit()
        assert (
            session.execute(
                text("SELECT trashed_at FROM asset_folder_placements WHERE logical_asset_id = :d"),
                {"d": doc},
            ).scalar_one()
            is None
        )


def test_a_folder_is_visible_to_whoever_holds_its_scope_or_sees_something_inside(
    engine: Engine, owner_engine: Engine, access_fixture: AccessFixture
) -> None:
    f = access_fixture
    with tenant_scope(f.tenant), Session(owner_engine) as session:
        hr = library.create_folder(session, f.project, None, "HR")
        library.set_folder_access(session, f.project, hr, scopes=_scopes(f, f.first), markings=[])
        session.commit()

    def visible() -> bool:
        with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
            return bool(
                session.execute(
                    text("SELECT count(*) FROM asset_folders WHERE id = :id"), {"id": hr}
                ).scalar_one()
            )

    assert not visible()
    with Session(owner_engine) as session:
        replace_principal_grants(
            session,
            f.project,
            f.principal,
            source_kind="direct",
            source_id=uuid.uuid4(),
            key_ids=[f.first],
        )
        session.commit()
    assert visible()


def test_the_runtime_role_cannot_write_folders_or_placements_directly(
    engine: Engine, owner_engine: Engine, access_fixture: AccessFixture
) -> None:
    f = access_fixture
    with tenant_scope(f.tenant), Session(owner_engine) as session:
        root = library.project_root(session, f.project)
        session.commit()
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        changed = session.execute(
            text("UPDATE asset_folders SET name = 'x' WHERE id = :id"), {"id": root}
        )
        assert changed.rowcount == 0
        removed = session.execute(text("DELETE FROM asset_folders WHERE id = :id"), {"id": root})
        assert removed.rowcount == 0
        with pytest.raises(DBAPIError):
            session.execute(
                text(
                    "INSERT INTO asset_folders (project_id, tenant_id, parent_id, name) "
                    "VALUES (:p, :t, :r, 'direct')"
                ),
                {"p": f.project, "t": f.tenant, "r": root},
            )
        session.rollback()
        with pytest.raises(LibraryError) as error:
            library.create_folder(session, f.project, root, "Unauthorized definer call")
        assert error.value.status_code == 403
        session.rollback()
    with Session(owner_engine) as session:
        session.execute(
            text("UPDATE users SET tenant_id=:tenant WHERE id=:id"),
            {"tenant": f.tenant, "id": uuid.UUID(f.principal.principal_id)},
        )
        session.commit()
    actor = AuthUser(
        user_id=f.principal.principal_id,
        email="reader@example.test",
        display_name="Reader",
        tenant_id=f.tenant,
    )
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        assert library.create_folder(session, f.project, root, "Mine", actor=actor)
        session.commit()


def test_a_creation_request_can_name_the_folder_for_what_it_creates(
    owner_engine: Engine, access_fixture: AccessFixture
) -> None:
    f = access_fixture
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(owner_engine) as session:
        target = library.create_folder(session, f.project, None, "Inbox")
        session.commit()
        session.execute(
            text("SELECT set_config('lodge.library_folder_id', :f, true)"), {"f": str(target)}
        )
        doc = _document(session, f)
        assert _folder_of(session, f, doc) == target


def test_an_unavailable_requested_folder_cannot_fall_back_to_open_root(
    owner_engine: Engine, access_fixture: AccessFixture
) -> None:
    f = access_fixture
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(owner_engine) as session:
        with library_folder_scope(uuid.uuid4()):
            with pytest.raises(DBAPIError) as error:
                _document(session, f, "Must not escape its requested folder")
        assert error.value.orig.pgcode == "42501"
        session.rollback()
        assert not session.execute(
            text("SELECT 1 FROM documents WHERE project_id=:project AND title=:title"),
            {"project": f.project, "title": "Must not escape its requested folder"},
        ).first()


def test_ensure_paths_builds_nested_folders(
    owner_engine: Engine, access_fixture: AccessFixture
) -> None:
    f = access_fixture
    with tenant_scope(f.tenant), Session(owner_engine) as session:
        mapping = library.ensure_paths(
            session, f.project, None, ["Reports/2026/Q1", "Reports/2026/Q2", "Notes"]
        )
        assert set(mapping) == {
            "Reports",
            "Reports/2026",
            "Reports/2026/Q1",
            "Reports/2026/Q2",
            "Notes",
        }
        parent = session.execute(
            text("SELECT parent_id FROM asset_folders WHERE id = :id"),
            {"id": mapping["Reports/2026/Q1"]},
        ).scalar_one()
        assert parent == mapping["Reports/2026"]


def test_a_branch_copy_follows_its_logical_assets_folder(
    owner_engine: Engine, access_fixture: AccessFixture
) -> None:
    from backend.core.ontology.branch_scope import selected_branch_scope
    from backend.models.project_branches import ProjectBranch
    from backend.modules.project_branches.copy_on_write import ensure_working_copy

    f = access_fixture
    with tenant_scope(f.tenant), Session(owner_engine) as session:
        doc = _document(session, f)
        branch = ProjectBranch(project_id=f.project, tenant_id=f.tenant, name="Drafting")
        session.add(branch)
        session.commit()
        with selected_branch_scope(branch.id):
            row = session.get(Document, doc)
            working = ensure_working_copy(
                session, row, resource_kind="document", display_name=row.title
            )
            working_id = working.id
            session.commit()
        assert working_id != doc
        placed = (
            session.execute(
                text("SELECT logical_asset_id FROM asset_folder_placements WHERE project_id = :p"),
                {"p": f.project},
            )
            .scalars()
            .all()
        )
        assert placed == [doc]

        secret = library.create_folder(session, f.project, None, "Secret")
        library.set_folder_access(session, f.project, secret, scopes=[], markings=[f.marking])
        library.move_items(session, f.project, [ItemRef("document", working_id)], secret)
        session.commit()
        for instance in (doc, working_id):
            assert _requirement(session, instance)[1] == [f.marking]


def test_a_folder_is_visible_when_something_inside_is(
    engine: Engine, owner_engine: Engine, access_fixture: AccessFixture
) -> None:
    f = access_fixture
    with tenant_scope(f.tenant), Session(owner_engine) as session:
        outer = library.create_folder(session, f.project, None, "Toledo")
        library.set_folder_access(
            session, f.project, outer, scopes=_scopes(f, f.first), markings=[]
        )
        inner = library.create_folder(session, f.project, outer, "Quality")
        library.set_folder_access(
            session, f.project, inner, scopes=_scopes(f, f.second), markings=[]
        )
        doc = _document(session, f)
        library.move_items(session, f.project, [ItemRef("document", doc)], inner)
        session.commit()
        replace_principal_grants(
            session,
            f.project,
            f.principal,
            source_kind="direct",
            source_id=uuid.uuid4(),
            key_ids=[f.second],
        )
        session.commit()

    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        seen = set(session.execute(text("SELECT id FROM asset_folders")).scalars())
        assert {outer, inner} <= seen
        assert (
            session.execute(
                text("SELECT count(*) FROM asset_folder_placements WHERE logical_asset_id = :d"),
                {"d": doc},
            ).scalar_one()
            == 1
        )


def test_a_pending_folder_trash_blocks_creation_then_refuses_the_closed_destination(
    engine: Engine, owner_engine: Engine, access_fixture: AccessFixture
) -> None:
    import time
    from concurrent.futures import ThreadPoolExecutor
    from queue import Queue

    f = access_fixture
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(owner_engine) as session:
        target = library.create_folder(session, f.project, None, "Closing folder")
        session.commit()
    pids: Queue[int] = Queue()

    def create_document() -> str | None:
        with (
            tenant_scope(f.tenant),
            principal_scope(f.principal),
            library_folder_scope(target),
            Session(engine) as session,
        ):
            pids.put(session.execute(text("SELECT pg_backend_pid()")).scalar_one())
            try:
                _document(session, f, "Must not land in trash")
            except DBAPIError as error:
                session.rollback()
                return error.orig.pgcode
            return None

    with tenant_scope(f.tenant), principal_scope(f.principal), Session(owner_engine) as mutation:
        library.trash_items(mutation, f.project, [ItemRef(FOLDER, target)])
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(create_document)
            pid = pids.get(timeout=5)
            deadline = time.monotonic() + 5
            waiting = False
            try:
                while time.monotonic() < deadline:
                    with owner_engine.connect() as observer:
                        waiting = (
                            observer.execute(
                                text(
                                    "SELECT wait_event='advisory' "
                                    "FROM pg_stat_activity WHERE pid=:pid"
                                ),
                                {"pid": pid},
                            ).scalar_one_or_none()
                            is True
                        )
                    if waiting:
                        break
                    time.sleep(0.01)
                assert waiting, "new placement did not wait for the in-flight folder mutation"
            finally:
                mutation.commit()
            assert future.result(timeout=5) == "42501"
    with Session(owner_engine) as session:
        assert (
            session.execute(
                text("SELECT count(*) FROM documents WHERE project_id=:project AND title=:title"),
                {"project": f.project, "title": "Must not land in trash"},
            ).scalar_one()
            == 0
        )
