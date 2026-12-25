"""An asset deleted forever comes back into the Library when a sync revives its row."""

from __future__ import annotations

import os
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlmodel import Session

from backend.core.auth.base import AuthUser
from backend.core.ingestion.tracker import record_processed
from backend.core.middleware.library_context import (
    library_destination_scope,
    library_folder_scope,
)
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.access.users import User
from backend.models.documents.documents import Document
from backend.models.project_branches import ProjectBranch
from backend.models.projects.members import ProjectMember
from backend.models.tables.data_tables import DataTable
from backend.modules.library import operations as library
from backend.modules.library.operations import ItemRef
from backend.modules.permissions.data_access import sharing
from backend.modules.permissions.data_access.governance_worker import drain
from backend.tests.support.data_access import AccessFixture
from backend.tests.support.data_access import access_fixture as access_fixture
from backend.workers import access_context

pytestmark = pytest.mark.integration

_MIGRATION = (
    Path(__file__).resolve().parents[3]
    / "migrations"
    / "sql"
    / "0775_library_replace_revived_assets.sql"
)


@dataclass
class Revival:
    f: AccessFixture
    connector: uuid.UUID
    alice: uuid.UUID
    bob: uuid.UUID


@pytest.fixture
def revival(owner_engine: Engine, access_fixture: AccessFixture) -> Iterator[Revival]:
    f = access_fixture
    connector = uuid.uuid4()
    people: list[uuid.UUID] = []
    with Session(owner_engine) as session:
        session.execute(
            text(
                "INSERT INTO connector_configs (id, tenant_id, project_id, connector_type, "
                "credentials_encrypted, created_at, updated_at) "
                "VALUES (:id, :t, :p, 'google_drive', '', now(), now())"
            ),
            {"id": connector, "t": f.tenant, "p": f.project},
        )
        editor = session.execute(
            text(
                "SELECT id FROM role_definitions WHERE builtin AND key = 'editor' "
                "AND scope = 'project' AND tenant_id IS NULL"
            )
        ).scalar_one()
        for name in ("Alice", "Bob"):
            member = User(
                tenant_id=f.tenant,
                email=f"{name.lower()}-{uuid.uuid4().hex}@example.test",
                display_name=name,
            )
            session.add(member)
            session.flush()
            session.add(
                ProjectMember(
                    project_id=f.project, tenant_id=f.tenant, user_id=member.id, role_id=editor
                )
            )
            people.append(member.id)
        session.commit()
    try:
        yield Revival(f, connector, people[0], people[1])
    finally:
        with owner_engine.begin() as connection:
            for statement in (
                "DELETE FROM project_members WHERE project_id = :p",
                "DELETE FROM access_work WHERE project_id = :p",
                "DELETE FROM lodge_private.access_sharing_decisions WHERE project_id = :p",
                "DELETE FROM data_tables WHERE project_id = :p",
                "DELETE FROM connector_configs WHERE project_id = :p",
            ):
                connection.execute(text(statement), {"p": f.project})
            connection.execute(
                text("DELETE FROM domain_events WHERE actor_id = ANY(:ids)"), {"ids": people}
            )


@contextmanager
def _system(owner_engine: Engine, r: Revival) -> Iterator[Session]:
    with tenant_scope(r.f.tenant), Session(owner_engine) as session:
        yield session


@contextmanager
def _person(
    engine: Engine, r: Revival, who: uuid.UUID, *, personal: bool = False
) -> Iterator[Session]:
    with (
        tenant_scope(r.f.tenant),
        principal_scope(AccessPrincipal("user", str(who))),
        library_folder_scope(None),
        library_destination_scope("personal" if personal else None),
        Session(engine) as session,
    ):
        yield session


def _actor(session: Session, who: uuid.UUID) -> AuthUser:
    user = session.get(User, who)
    assert user is not None
    return AuthUser(
        user_id=str(user.id),
        email=user.email,
        display_name=user.display_name,
        tenant_id=user.tenant_id,
        is_admin=user.is_admin,
    )


def _placement(owner_engine: Engine, r: Revival, kind: str, asset: uuid.UUID):
    with Session(owner_engine) as session:
        return session.execute(
            text(
                "SELECT p.folder_id, p.trashed_at, p.trashed_by, p.trash_id, p.trash_root, "
                "p.purged_at, f.kind AS folder_kind, f.owner_user_id "
                "FROM asset_folder_placements p JOIN asset_folders f ON f.id = p.folder_id "
                "WHERE p.project_id = :p AND p.asset_kind = :k AND p.logical_asset_id = :a"
            ),
            {"p": r.f.project, "k": kind, "a": asset},
        ).one()


def _assert_live(placement) -> None:
    assert placement.trashed_at is None and placement.trashed_by is None
    assert placement.trash_id is None and placement.trash_root is False
    assert placement.purged_at is None


def _delete_forever(
    session: Session, r: Revival, kind: str, asset: uuid.UUID, actor: AuthUser | None = None
) -> None:
    trashed = library.trash_items(session, r.f.project, [ItemRef(kind, asset)], actor=actor)
    library.delete_forever(session, r.f.project, [trashed[0].trash_id], actor=actor)
    session.commit()


def _ingest(session: Session, r: Revival, source_path: str) -> Document:
    return record_processed(
        session,
        source_path=source_path,
        title="Budget.pdf",
        mime_type="application/pdf",
        project_id=r.f.project,
        content_hash=uuid.uuid4().hex,
        chunk_count=1,
        connector_config_id=r.connector,
        snapshot_on_complete=False,
        tenant_id=r.f.tenant,
    )


def _reads(engine: Engine, r: Revival, who: uuid.UUID, doc: uuid.UUID) -> bool:
    with _person(engine, r, who) as session:
        return (
            session.scalar(text("SELECT id FROM documents WHERE id = :d"), {"d": doc}) is not None
        )


def _restricted(owner_engine: Engine, r: Revival, doc: uuid.UUID) -> bool:
    with Session(owner_engine) as session:
        return session.execute(
            text("SELECT lodge_private.sharing_state(:p, 'document', :d)"),
            {"p": r.f.project, "d": doc},
        ).scalar_one()["restricted"]


def test_a_resynced_connector_table_returns_to_the_library_root(
    owner_engine: Engine, revival: Revival
) -> None:
    r = revival
    with _system(owner_engine, r) as session:
        root = library.project_root(session, r.f.project)
        reports = library.create_folder(session, r.f.project, None, "Reports")
        table = DataTable(
            tenant_id=r.f.tenant,
            project_id=r.f.project,
            display_name="Budget",
            pg_table_name=f"dt_{uuid.uuid4().hex}",
            storage_format="native",
            connector_config_id=r.connector,
            source_path="drive://budget.xlsx",
        )
        session.add(table)
        session.commit()
        table_id = table.id
        library.move_items(session, r.f.project, [ItemRef("datatable", table_id)], reports)
        _delete_forever(session, r, "datatable", table_id)
        assert _placement(owner_engine, r, "datatable", table_id).purged_at is not None

        # What create_table_from_dataframe does for a matched connector resync.
        revived = session.get(DataTable, table_id)
        assert revived is not None and revived.archived_at is not None
        revived.archived_at = None
        session.add(revived)
        session.commit()

    placement = _placement(owner_engine, r, "datatable", table_id)
    _assert_live(placement)
    assert placement.folder_id == root
    with _system(owner_engine, r) as session:
        listed = session.execute(
            text(
                "SELECT logical_asset_id FROM asset_folder_placements WHERE folder_id = :f "
                "AND trashed_at IS NULL AND purged_at IS NULL"
            ),
            {"f": root},
        ).scalars()
        assert table_id in set(listed)


def test_a_reingested_document_returns_to_the_library_root(
    engine: Engine, owner_engine: Engine, revival: Revival
) -> None:
    r = revival
    source = f"drive://{uuid.uuid4()}/budget.pdf"
    with _system(owner_engine, r) as session:
        root = library.project_root(session, r.f.project)
        doc = _ingest(session, r, source).id
        _delete_forever(session, r, "document", doc)
        state = session.execute(
            text("SELECT archived_at, deleted_at FROM documents WHERE id = :d"), {"d": doc}
        ).one()
        assert state.archived_at is not None and state.deleted_at is not None

        again = _ingest(session, r, source)
        assert again.id == doc and again.deleted_at is None and again.archived_at is None
    placement = _placement(owner_engine, r, "document", doc)
    _assert_live(placement)
    assert placement.folder_id == root
    assert _reads(engine, r, r.bob, doc)


def test_a_library_restore_still_returns_items_to_their_folder(
    owner_engine: Engine, revival: Revival
) -> None:
    r = revival
    with _system(owner_engine, r) as session:
        reports = library.create_folder(session, r.f.project, None, "Reports")
        doc = _ingest(session, r, f"drive://{uuid.uuid4()}/memo.pdf").id
        library.move_items(session, r.f.project, [ItemRef("document", doc)], reports)
        trashed = library.trash_items(session, r.f.project, [ItemRef("document", doc)])
        session.commit()
        library.restore_trash(session, r.f.project, [trashed[0].trash_id])
        session.commit()
        placements = session.execute(
            text(
                "SELECT count(*) FROM asset_folder_placements "
                "WHERE project_id = :p AND logical_asset_id = :d"
            ),
            {"p": r.f.project, "d": doc},
        ).scalar_one()
    assert placements == 1
    placement = _placement(owner_engine, r, "document", doc)
    _assert_live(placement)
    assert placement.folder_id == reports


def test_a_revived_my_files_item_follows_the_new_asset_destination(
    engine: Engine, owner_engine: Engine, revival: Revival
) -> None:
    r = revival
    first, second = (f"drive://{uuid.uuid4()}/{name}.pdf" for name in ("plan", "notes"))
    with _person(engine, r, r.alice, personal=True) as session:
        alice = _actor(session, r.alice)
        to_root = _ingest(session, r, first).id
        to_mine = _ingest(session, r, second).id
    personal = _placement(owner_engine, r, "document", to_root)
    assert personal.folder_kind == "personal" and personal.owner_user_id == r.alice
    assert not _reads(engine, r, r.bob, to_root)
    with _person(engine, r, r.alice) as session:
        _delete_forever(session, r, "document", to_root, alice)
        _delete_forever(session, r, "document", to_mine, alice)

    # Automation without a destination: the root, open to the project, with
    # the private sharing of the My files it was deleted from withdrawn.
    with _system(owner_engine, r) as session:
        _ingest(session, r, first)
    placement = _placement(owner_engine, r, "document", to_root)
    _assert_live(placement)
    assert placement.folder_kind == "folder" and placement.owner_user_id is None
    assert not _restricted(owner_engine, r, to_root)
    assert _reads(engine, r, r.bob, to_root)

    # The owner's own request: back in their My files, private to them.
    with _person(engine, r, r.alice, personal=True) as session:
        _ingest(session, r, second)
    placement = _placement(owner_engine, r, "document", to_mine)
    _assert_live(placement)
    assert placement.folder_id == personal.folder_id
    assert _restricted(owner_engine, r, to_mine)
    assert _reads(engine, r, r.alice, to_mine) and not _reads(engine, r, r.bob, to_mine)


def test_someone_else_reviving_a_shared_my_files_item_is_not_moving_it(
    engine: Engine, owner_engine: Engine, revival: Revival, monkeypatch: pytest.MonkeyPatch
) -> None:
    r = revival
    source = f"drive://{uuid.uuid4()}/shared.pdf"
    with _person(engine, r, r.alice, personal=True) as session:
        doc = _ingest(session, r, source).id
    with _person(engine, r, r.alice) as session:
        state = sharing.sharing_state(session, r.f.project, "document", doc, r.alice)
        sharing.update_sharing(
            session,
            r.f.project,
            "document",
            doc,
            r.alice,
            expected_revision=state["revision"],
            general_access="restricted",
            recipients=[
                {"principal_kind": "user", "principal_id": str(r.alice), "role": "editor"},
                {"principal_kind": "user", "principal_id": str(r.bob), "role": "editor"},
            ],
        )
        session.commit()
    monkeypatch.setattr(access_context, "_worker_pid", os.getpid())
    with principal_scope(None), access_context.scheduler_access_scope():
        drain(lambda: Session(owner_engine), max_batches=20)
    assert _reads(engine, r, r.bob, doc)
    with _person(engine, r, r.alice) as session:
        _delete_forever(session, r, "document", doc, _actor(session, r.alice))

    # Bob's request brings the row back. Only Alice may move items out of her My
    # files, but this is a new placement, not a move. Bob did not create it, so
    # it cannot default into his My files either: it lands in the root.
    with _person(engine, r, r.bob, personal=True) as session:
        session.execute(
            text("UPDATE documents SET deleted_at = NULL, archived_at = NULL WHERE id = :d"),
            {"d": doc},
        )
        session.commit()
    placement = _placement(owner_engine, r, "document", doc)
    _assert_live(placement)
    assert placement.folder_kind == "folder" and placement.owner_user_id is None
    assert not _restricted(owner_engine, r, doc)
    with Session(owner_engine) as session:
        creator = session.execute(
            text("SELECT placed_by FROM asset_folder_placements WHERE logical_asset_id = :d"),
            {"d": doc},
        ).scalar_one()
    assert creator == r.alice


def test_a_revival_inside_a_branch_replaces_the_placement_like_an_insert(
    owner_engine: Engine, revival: Revival
) -> None:
    from backend.core.ontology.branch_scope import selected_branch_scope

    r = revival
    source = f"drive://{uuid.uuid4()}/branch.pdf"
    with _system(owner_engine, r) as session:
        root = library.project_root(session, r.f.project)
        branch = ProjectBranch(project_id=r.f.project, tenant_id=r.f.tenant, name="Resync")
        session.add(branch)
        session.commit()
        branch_id = branch.id
        # A document the branch itself created is placed by the insert trigger.
        with selected_branch_scope(branch_id):
            doc = _ingest(session, r, source).id
        _delete_forever(session, r, "document", doc)
        with selected_branch_scope(branch_id):
            again = _ingest(session, r, source)
            assert again.id == doc and again.project_branch_id == branch_id
            assert again.deleted_at is None and again.archived_at is None
    placement = _placement(owner_engine, r, "document", doc)
    _assert_live(placement)
    assert placement.folder_id == root


def test_the_repair_replaces_only_stranded_connector_output(
    owner_engine: Engine, revival: Revival
) -> None:
    r = revival
    with _system(owner_engine, r) as session:
        root = library.project_root(session, r.f.project)
        synced = _ingest(session, r, f"drive://{uuid.uuid4()}/synced.pdf").id
        uploaded = Document(
            tenant_id=r.f.tenant, project_id=r.f.project, title="Upload", source_path="/upload"
        )
        session.add(uploaded)
        session.commit()
        upload = uploaded.id
        for doc in (synced, upload):
            _delete_forever(session, r, "document", doc)
    # The state production reached before this migration: the row came back
    # while its placement stayed purged.
    with owner_engine.begin() as connection:
        connection.execute(text("ALTER TABLE documents DISABLE TRIGGER lodge_place_revived_asset"))
        connection.execute(
            text("UPDATE documents SET deleted_at = NULL, archived_at = NULL WHERE id = ANY(:ids)"),
            {"ids": [synced, upload]},
        )
        connection.execute(text("ALTER TABLE documents ENABLE TRIGGER lodge_place_revived_asset"))
    assert _placement(owner_engine, r, "document", synced).purged_at is not None

    source = _MIGRATION.read_text()
    start = source.index("DO $repair$")
    repair = source[start : source.index("$repair$;", start) + len("$repair$;")]
    with owner_engine.begin() as connection:
        # Without parameters the driver leaves the block's format() patterns alone.
        connection.connection.cursor().execute(repair)

    placement = _placement(owner_engine, r, "document", synced)
    _assert_live(placement)
    assert placement.folder_id == root
    assert _placement(owner_engine, r, "document", upload).purged_at is not None


def test_every_placed_table_watches_for_revival(owner_engine: Engine) -> None:
    with Session(owner_engine) as session:
        placed, watched = (
            set(
                session.execute(
                    text("SELECT tgrelid::regclass::text FROM pg_trigger WHERE tgname = :name"),
                    {"name": name},
                ).scalars()
            )
            for name in ("lodge_place_new_asset", "lodge_place_revived_asset")
        )
    assert placed and placed == watched


def test_a_revived_asset_keeps_the_requirement_its_old_folder_gave_it(
    owner_engine: Engine, revival: Revival
) -> None:
    r = revival
    source = f"drive://{uuid.uuid4()}/salaries.pdf"
    with _system(owner_engine, r) as session:
        root = library.project_root(session, r.f.project)
        hr = library.create_folder(session, r.f.project, None, "HR")
        library.set_folder_access(session, r.f.project, hr, scopes=[], markings=[r.f.marking])
        doc = _ingest(session, r, source).id
        library.move_items(session, r.f.project, [ItemRef("document", doc)], hr)
        _delete_forever(session, r, "document", doc)
        _ingest(session, r, source)
        markings = session.execute(
            text(
                "SELECT t.markings FROM documents d "
                "JOIN access_tuples t ON t.id = d.access_tuple_id WHERE d.id = :d"
            ),
            {"d": doc},
        ).scalar_one()
    assert markings == [r.f.marking]
    placement = _placement(owner_engine, r, "document", doc)
    _assert_live(placement)
    assert placement.folder_id == root
