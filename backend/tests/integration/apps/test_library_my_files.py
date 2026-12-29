"""My files: private-by-default placement, owner-only privacy, sharing, moves and offboarding."""

from __future__ import annotations

import json
import os
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.auth.base import AuthUser
from backend.core.middleware.library_context import (
    DeferredDestination,
    deferred_destination_scope,
    library_destination_scope,
    library_folder_scope,
)
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.access.groups import Group, GroupMember
from backend.models.access.users import User
from backend.models.documents.documents import Document
from backend.models.project_branches import ProjectBranch
from backend.models.projects.members import ProjectMember
from backend.models.workspaces.app import AppWorkspace
from backend.modules.library import my_files
from backend.modules.library import operations as library
from backend.modules.library.destinations import automation_folder
from backend.modules.library.my_files import my_app_versions
from backend.modules.library.operations import ItemRef, LibraryError
from backend.modules.library.views import ViewRequest
from backend.modules.permissions.data_access import sharing
from backend.modules.permissions.data_access.governance_worker import drain
from backend.modules.permissions.data_access.rule_store import RuleError, parse_rule, validate_rule
from backend.tests.support.data_access import AccessFixture
from backend.tests.support.data_access import access_fixture as access_fixture
from backend.workers import access_context


@dataclass
class Team:
    f: AccessFixture
    admin: uuid.UUID
    alice: uuid.UUID
    bob: uuid.UUID


@pytest.fixture
def team(owner_engine: Engine, access_fixture: AccessFixture) -> Iterator[Team]:
    f = access_fixture
    admin = uuid.UUID(f.principal.principal_id)
    people: list[uuid.UUID] = []
    with Session(owner_engine) as session:
        session.execute(text("UPDATE users SET is_admin = true WHERE id = :u"), {"u": admin})
        editor = session.execute(
            text(
                "SELECT id FROM role_definitions WHERE builtin AND key = 'editor' "
                "AND scope = 'project' AND tenant_id IS NULL"
            )
        ).scalar_one()
        for name in ("Alice", "Bob"):
            person = User(
                tenant_id=f.tenant,
                email=f"{name.lower()}-{uuid.uuid4().hex}@example.test",
                display_name=name,
            )
            session.add(person)
            session.flush()
            session.add(
                ProjectMember(
                    project_id=f.project, tenant_id=f.tenant, user_id=person.id, role_id=editor
                )
            )
            people.append(person.id)
        session.commit()
    try:
        yield Team(f, admin, people[0], people[1])
    finally:
        with owner_engine.begin() as connection:
            connection.execute(
                text("DELETE FROM project_members WHERE project_id = :p"), {"p": f.project}
            )
            connection.execute(
                text("DELETE FROM access_work WHERE project_id = :p"), {"p": f.project}
            )
            connection.execute(
                text("DELETE FROM lodge_private.access_sharing_decisions WHERE project_id = :p"),
                {"p": f.project},
            )
            connection.execute(
                text("DELETE FROM group_members WHERE user_id = ANY(:ids)"), {"ids": people}
            )
            connection.execute(
                text("DELETE FROM domain_events WHERE actor_id = ANY(:ids)"), {"ids": people}
            )


@contextmanager
def person(
    engine: Engine,
    t: Team,
    who: uuid.UUID,
    *,
    personal: bool = False,
    folder: uuid.UUID | None = None,
) -> Iterator[Session]:
    with (
        tenant_scope(t.f.tenant),
        principal_scope(AccessPrincipal("user", str(who))),
        library_folder_scope(folder),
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


def _create(session: Session, t: Team, title: str = "Plan") -> uuid.UUID:
    document = Document(
        project_id=t.f.project, tenant_id=t.f.tenant, title=title, source_path=f"/{uuid.uuid4()}"
    )
    session.add(document)
    session.commit()
    return document.id


def _placement(owner_engine: Engine, t: Team, doc: uuid.UUID):
    with Session(owner_engine) as session:
        return session.execute(
            text(
                "SELECT f.id AS folder_id, f.kind, f.owner_user_id, f.parent_id "
                "FROM asset_folder_placements p JOIN asset_folders f ON f.id = p.folder_id "
                "WHERE p.project_id = :p AND p.asset_kind = 'document' AND p.logical_asset_id = :d"
            ),
            {"p": t.f.project, "d": doc},
        ).one()


def _sharing(owner_engine: Engine, t: Team, doc: uuid.UUID) -> dict:
    with Session(owner_engine) as session:
        return session.execute(
            text("SELECT lodge_private.sharing_state(:p, 'document', :d)"),
            {"p": t.f.project, "d": doc},
        ).scalar_one()


def _reads(engine: Engine, t: Team, who: uuid.UUID, doc: uuid.UUID) -> bool:
    with person(engine, t, who) as session:
        return (
            session.scalar(text("SELECT id FROM documents WHERE id = :d"), {"d": doc}) is not None
        )


def _sees_folder(engine: Engine, t: Team, who: uuid.UUID, folder: uuid.UUID) -> bool:
    with person(engine, t, who) as session:
        return (
            session.scalar(text("SELECT id FROM asset_folders WHERE id = :f"), {"f": folder})
            is not None
        )


def _drain(owner_engine: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(access_context, "_worker_pid", os.getpid())
    with principal_scope(None), access_context.scheduler_access_scope():
        drain(lambda: Session(owner_engine), max_batches=20)


def test_a_persons_new_item_lands_privately_in_their_my_files(
    engine: Engine, owner_engine: Engine, team: Team
) -> None:
    t = team
    with person(engine, t, t.alice, personal=True) as session:
        first = _create(session, t, "Notes")
        second = _create(session, t, "Draft")
    placed = _placement(owner_engine, t, first)
    assert placed.kind == "personal" and placed.owner_user_id == t.alice
    assert _placement(owner_engine, t, second).folder_id == placed.folder_id
    state = _sharing(owner_engine, t, first)
    assert state["restricted"] is True
    assert [r["principal_id"] for r in state["recipients"]] == [str(t.alice)]
    # The creator opens it in the same moment; nobody else can, administrators included.
    assert _reads(engine, t, t.alice, first) and _reads(engine, t, t.alice, second)
    assert not _reads(engine, t, t.bob, first)
    assert not _reads(engine, t, t.admin, first)


def test_an_administrator_cannot_browse_or_open_another_persons_my_files(
    engine: Engine, owner_engine: Engine, team: Team
) -> None:
    t = team
    with person(engine, t, t.alice, personal=True) as session:
        doc = _create(session, t)
    folder = _placement(owner_engine, t, doc).folder_id
    assert _sees_folder(engine, t, t.alice, folder)
    assert not _sees_folder(engine, t, t.admin, folder)
    assert not _sees_folder(engine, t, t.bob, folder)
    with person(engine, t, t.admin) as session:
        assert (
            session.scalar(
                text(
                    "SELECT count(*) FROM asset_folders WHERE kind = 'personal' AND project_id = :p"
                ),
                {"p": t.f.project},
            )
            == 0
        )
        assert (
            session.scalar(
                text("SELECT lodge_library_item_owner(:p, 'document', :d)"),
                {"p": t.f.project, "d": doc},
            )
            is None
        )
        # Opening the Share dialog requires reading the item, which the
        # administrator cannot do.
        with pytest.raises((DBAPIError, PermissionError)):
            sharing.sharing_state(session, t.f.project, "document", doc, t.admin)


def test_no_one_can_grant_themselves_a_sharing_key(
    engine: Engine, owner_engine: Engine, team: Team
) -> None:
    t = team
    with person(engine, t, t.alice, personal=True) as session:
        doc = _create(session, t)
    with Session(owner_engine) as session:
        dimension = session.execute(
            text(
                "SELECT id FROM access_dimensions WHERE project_id = :p "
                "AND lodge_access_local_key(key) LIKE 'sharing\\_%'"
            ),
            {"p": t.f.project},
        ).scalar_one()
        definition = {
            "kind": "grant",
            "selector": {
                "source": "direct",
                "principal_kind": "user",
                "principal_id": str(t.admin),
            },
            "scopes": [
                {
                    "dimension_id": str(dimension),
                    "values": {"source": "constant", "values": ["admitted"]},
                }
            ],
            "clearances": [],
        }
        with pytest.raises(RuleError):
            validate_rule(session, t.f.project, parse_rule(definition))
        with pytest.raises(DBAPIError) as refused:
            session.execute(
                text(
                    "INSERT INTO access_rules(project_id, tenant_id, kind, name, definition) "
                    "VALUES (:p, :t, 'grant', 'Let me in', CAST(:d AS jsonb))"
                ),
                {"p": t.f.project, "t": t.f.tenant, "d": json.dumps(definition)},
            )
        assert refused.value.orig.pgcode == "42501"
    assert not _reads(engine, t, t.admin, doc)


def test_a_named_folder_wins_and_automation_never_creates_private_items(
    engine: Engine, owner_engine: Engine, team: Team
) -> None:
    t = team
    with tenant_scope(t.f.tenant), Session(owner_engine) as session:
        root = library.project_root(session, t.f.project)
        reports = library.create_folder(session, t.f.project, None, "Reports")
        session.commit()
        # System work with no destination: the root, open to the project.
        automated = _create(session, t, "Nightly export")
    assert _placement(owner_engine, t, automated).folder_id == root
    assert not _sharing(owner_engine, t, automated)["restricted"]

    with person(engine, t, t.alice, personal=True, folder=reports) as session:
        in_folder = _create(session, t)
    assert _placement(owner_engine, t, in_folder).folder_id == reports
    assert not _sharing(owner_engine, t, in_folder)["restricted"]
    assert _reads(engine, t, t.bob, in_folder)

    # Automation inside a person's turn (a pipeline step) stays shared.
    with (
        person(engine, t, t.alice, personal=True) as session,
        library_destination_scope("shared"),
    ):
        pipeline_output = _create(session, t)
    assert _placement(owner_engine, t, pipeline_output).folder_id == root
    assert _reads(engine, t, t.bob, pipeline_output)

    # A pipeline placed in someone's My files writes to the root, not there.
    with person(engine, t, t.alice, personal=True) as session:
        private = _create(session, t)
    with tenant_scope(t.f.tenant), Session(owner_engine) as session:
        assert automation_folder(session, t.f.project, "document", in_folder) == reports
        assert automation_folder(session, t.f.project, "document", private) is None


def test_a_deferred_upload_keeps_the_destination_its_request_chose(
    engine: Engine, owner_engine: Engine, team: Team
) -> None:
    t = team
    with (
        tenant_scope(t.f.tenant),
        deferred_destination_scope(DeferredDestination(None, t.alice)),
        Session(owner_engine) as session,
    ):
        uploaded = _create(session, t, "upload.csv")
    placed = _placement(owner_engine, t, uploaded)
    assert placed.kind == "personal" and placed.owner_user_id == t.alice
    assert _reads(engine, t, t.alice, uploaded) and not _reads(engine, t, t.bob, uploaded)


def test_sharing_one_item_reaches_only_its_recipients_and_shared_with_me(
    engine: Engine, owner_engine: Engine, team: Team, monkeypatch: pytest.MonkeyPatch
) -> None:
    t = team
    with person(engine, t, t.alice, personal=True) as session:
        shared = _create(session, t, "Shared plan")
        kept = _create(session, t, "Private plan")
    folder = _placement(owner_engine, t, shared).folder_id
    with person(engine, t, t.alice) as session:
        # Alice is an editor: owners manage their own items' sharing.
        state = sharing.sharing_state(session, t.f.project, "document", shared, t.alice)
        sharing.update_sharing(
            session,
            t.f.project,
            "document",
            shared,
            t.alice,
            expected_revision=state["revision"],
            general_access="restricted",
            recipients=[
                {"principal_kind": "user", "principal_id": str(t.alice), "role": "viewer"},
                {"principal_kind": "user", "principal_id": str(t.bob), "role": "viewer"},
            ],
        )
        session.commit()
    _drain(owner_engine, monkeypatch)
    assert _reads(engine, t, t.bob, shared)
    assert not _reads(engine, t, t.bob, kept)
    assert not _sees_folder(engine, t, t.bob, folder)
    assert not _reads(engine, t, t.admin, shared)
    with person(engine, t, t.bob) as session:
        items, more = my_files.list_shared_with_me(session, ViewRequest(t.f.project, t.bob))
    assert [(item.id, item.owner_name) for item in items] == [(shared, "Alice")]
    assert items[0].shared_at is not None and not more
    with person(engine, t, t.alice) as session:
        own, _ = my_files.list_shared_with_me(session, ViewRequest(t.f.project, t.alice))
    assert own == []
    with person(engine, t, t.bob) as session:
        with pytest.raises((DBAPIError, PermissionError)):
            sharing.sharing_state(session, t.f.project, "document", shared, t.bob)


def test_items_shared_with_a_group_appear_for_its_members(
    engine: Engine, owner_engine: Engine, team: Team, monkeypatch: pytest.MonkeyPatch
) -> None:
    t = team
    with Session(owner_engine) as session:
        group = Group(name=f"Analysts {uuid.uuid4()}", tenant_id=t.f.tenant)
        session.add(group)
        session.flush()
        session.add(GroupMember(tenant_id=t.f.tenant, group_id=group.id, user_id=t.bob))
        session.commit()
        group_id = group.id
    try:
        with person(engine, t, t.alice, personal=True) as session:
            doc = _create(session, t)
        with person(engine, t, t.alice) as session:
            state = sharing.sharing_state(session, t.f.project, "document", doc, t.alice)
            sharing.update_sharing(
                session,
                t.f.project,
                "document",
                doc,
                t.alice,
                expected_revision=state["revision"],
                general_access="restricted",
                recipients=[
                    {"principal_kind": "user", "principal_id": str(t.alice), "role": "viewer"},
                    {"principal_kind": "group", "principal_id": str(group_id), "role": "viewer"},
                ],
            )
            session.commit()
        _drain(owner_engine, monkeypatch)
        with person(engine, t, t.bob) as session:
            items, _ = my_files.list_shared_with_me(session, ViewRequest(t.f.project, t.bob))
        assert [item.id for item in items] == [doc]
    finally:
        with Session(owner_engine) as session:
            session.execute(text("DELETE FROM group_members WHERE group_id = :g"), {"g": group_id})
            session.execute(text("DELETE FROM groups WHERE id = :g"), {"g": group_id})
            session.commit()


def test_moving_out_of_my_files_opens_items_unless_the_sharing_list_is_kept(
    engine: Engine, owner_engine: Engine, team: Team
) -> None:
    t = team
    with tenant_scope(t.f.tenant), Session(owner_engine) as session:
        team_folder = library.create_folder(session, t.f.project, None, "Team")
        session.commit()
    with person(engine, t, t.alice, personal=True) as session:
        opened = _create(session, t, "Opened")
        kept = _create(session, t, "Kept")
    with person(engine, t, t.alice) as session:
        actor = _actor(session, t.alice)
        crossing = my_files.my_files_crossing(
            session, t.f.project, t.alice, [ItemRef("document", opened)], team_folder
        )
        assert (crossing.leaving, crossing.entering) == (1, 0)
        library.move_items(
            session, t.f.project, [ItemRef("document", opened)], team_folder, actor=actor
        )
        library.move_items(
            session,
            t.f.project,
            [ItemRef("document", kept)],
            team_folder,
            keep_sharing=True,
            actor=actor,
        )
        session.commit()
    assert _placement(owner_engine, t, opened).folder_id == team_folder
    assert _reads(engine, t, t.bob, opened) and _reads(engine, t, t.admin, opened)
    assert not _sharing(owner_engine, t, opened)["restricted"]
    assert _placement(owner_engine, t, kept).folder_id == team_folder
    assert not _reads(engine, t, t.bob, kept)
    assert _reads(engine, t, t.alice, kept)


def test_only_the_owner_moves_items_into_or_out_of_their_my_files(
    engine: Engine, owner_engine: Engine, team: Team
) -> None:
    t = team
    with person(engine, t, t.alice, personal=True) as session:
        doc = _create(session, t)
    personal = _placement(owner_engine, t, doc).folder_id
    with tenant_scope(t.f.tenant), Session(owner_engine) as session:
        open_doc = _create(session, t, "Open")
    with person(engine, t, t.admin) as session:
        with pytest.raises(LibraryError) as refused:
            library.move_items(
                session,
                t.f.project,
                [ItemRef("document", open_doc)],
                personal,
                actor=_actor(session, t.admin),
            )
        assert refused.value.status_code == 403
    # Nor can anyone rename, move or trash the folder itself.
    with person(engine, t, t.alice) as session:
        with pytest.raises(LibraryError):
            library.rename_folder(
                session, t.f.project, personal, "Mine", actor=_actor(session, t.alice)
            )


def test_folders_inside_my_files_stay_private_and_carry_the_owner(
    engine: Engine, owner_engine: Engine, team: Team
) -> None:
    t = team
    with person(engine, t, t.alice, personal=True) as session:
        seed = _create(session, t)
    personal = _placement(owner_engine, t, seed).folder_id
    with person(engine, t, t.alice) as session:
        inner = library.create_folder(
            session, t.f.project, personal, "Drafts", actor=_actor(session, t.alice)
        )
        session.commit()
    with person(engine, t, t.alice, folder=inner) as session:
        doc = _create(session, t)
    assert _placement(owner_engine, t, doc).owner_user_id == t.alice
    assert _sharing(owner_engine, t, doc)["restricted"]
    assert not _sees_folder(engine, t, t.admin, inner)
    with tenant_scope(t.f.tenant), Session(owner_engine) as session:
        team_folder = library.create_folder(session, t.f.project, None, "Team")
        session.commit()
    with person(engine, t, t.alice) as session:
        library.move_items(
            session,
            t.f.project,
            [ItemRef("folder", inner)],
            team_folder,
            actor=_actor(session, t.alice),
        )
        session.commit()
    assert _placement(owner_engine, t, doc).owner_user_id is None
    assert _reads(engine, t, t.bob, doc) and _sees_folder(engine, t, t.bob, inner)


def test_a_departed_members_my_files_move_to_an_administrators_only_folder(
    engine: Engine, owner_engine: Engine, team: Team, monkeypatch: pytest.MonkeyPatch
) -> None:
    t = team
    with person(engine, t, t.alice, personal=True) as session:
        doc = _create(session, t)
    personal = _placement(owner_engine, t, doc).folder_id
    with Session(owner_engine) as session:
        session.execute(text("UPDATE users SET is_active = false WHERE id = :u"), {"u": t.alice})
        session.commit()
        queued = session.execute(
            text(
                "SELECT count(*) FROM access_work WHERE project_id = :p "
                "AND kind = 'library_offboard' AND payload->>'user_id' = :u"
            ),
            {"p": t.f.project, "u": str(t.alice)},
        ).scalar_one()
    assert queued == 1
    _drain(owner_engine, monkeypatch)
    placed = _placement(owner_engine, t, doc)
    assert placed.folder_id == personal and placed.kind == "former_member"
    with Session(owner_engine) as session:
        container = session.execute(
            text("SELECT kind, name FROM asset_folders WHERE id = :f"), {"f": placed.parent_id}
        ).one()
        name = session.execute(
            text("SELECT name FROM asset_folders WHERE id = :f"), {"f": personal}
        ).scalar_one()
    assert container == ("former_members", "Former members") and name == "Alice"
    assert not _sharing(owner_engine, t, doc)["restricted"]
    assert _reads(engine, t, t.admin, doc)
    assert _sees_folder(engine, t, t.admin, placed.parent_id)
    assert not _reads(engine, t, t.bob, doc)
    assert not _sees_folder(engine, t, t.bob, placed.parent_id)


def test_offboarding_waits_for_access_to_actually_end(
    engine: Engine, owner_engine: Engine, team: Team, monkeypatch: pytest.MonkeyPatch
) -> None:
    t = team
    with person(engine, t, t.bob, personal=True) as session:
        doc = _create(session, t)
    with Session(owner_engine) as session:
        session.execute(
            text("SELECT lodge_private.enqueue_offboarding(:u, ARRAY[CAST(:p AS uuid)])"),
            {"u": t.bob, "p": t.f.project},
        )
        session.commit()
    _drain(owner_engine, monkeypatch)
    assert _placement(owner_engine, t, doc).kind == "personal"
    with Session(owner_engine) as session:
        session.execute(
            text("DELETE FROM project_members WHERE project_id = :p AND user_id = :u"),
            {"p": t.f.project, "u": t.bob},
        )
        session.commit()
    _drain(owner_engine, monkeypatch)
    assert _placement(owner_engine, t, doc).kind == "former_member"


def test_a_branch_created_item_stays_private_in_its_creators_my_files_after_merge(
    engine: Engine, owner_engine: Engine, team: Team
) -> None:
    t = team
    with Session(owner_engine) as session:
        branch = ProjectBranch(
            tenant_id=t.f.tenant,
            project_id=t.f.project,
            name=f"my-files-{uuid.uuid4().hex[:8]}",
            clock_at=datetime.now(timezone.utc),
        )
        session.add(branch)
        session.commit()
        branch_id = branch.id
    with project_branch_scope(branch_id), person(engine, t, t.alice, personal=True) as session:
        document = Document(
            project_id=t.f.project,
            tenant_id=t.f.tenant,
            title="Branch draft",
            source_path=f"/{uuid.uuid4()}",
            project_branch_id=branch_id,
        )
        session.add(document)
        session.commit()
        doc = document.id
    before = _placement(owner_engine, t, doc)
    assert before.kind == "personal" and before.owner_user_id == t.alice
    # Merge promotes the same row to Main (merge_resources.promote_change).
    with Session(owner_engine) as session:
        session.execute(
            text("UPDATE documents SET project_branch_id = NULL WHERE id = :d"), {"d": doc}
        )
        session.commit()
    assert _placement(owner_engine, t, doc) == before
    assert _sharing(owner_engine, t, doc)["restricted"]
    assert _reads(engine, t, t.alice, doc) and not _reads(engine, t, t.admin, doc)


def test_moving_into_my_files_makes_your_own_items_private_and_refuses_others(
    engine: Engine, owner_engine: Engine, team: Team
) -> None:
    t = team
    with person(engine, t, t.alice, personal=True) as session:
        seed = _create(session, t)
    personal = _placement(owner_engine, t, seed).folder_id
    with tenant_scope(t.f.tenant), Session(owner_engine) as session:
        team_folder = library.create_folder(session, t.f.project, None, "Team")
        session.commit()
    with person(engine, t, t.alice, folder=team_folder) as session:
        mine = _create(session, t, "Mine")
    with person(engine, t, t.bob, folder=team_folder) as session:
        theirs = _create(session, t, "Theirs")
    with person(engine, t, t.alice) as session:
        actor = _actor(session, t.alice)
        crossing = my_files.my_files_crossing(
            session, t.f.project, t.alice, [ItemRef("document", mine)], personal
        )
        assert (crossing.leaving, crossing.entering) == (0, 1)
        library.move_items(session, t.f.project, [ItemRef("document", mine)], personal, actor=actor)
        session.commit()
        with pytest.raises(LibraryError) as refused:
            library.move_items(
                session, t.f.project, [ItemRef("document", theirs)], personal, actor=actor
            )
        assert refused.value.status_code == 403
    assert _sharing(owner_engine, t, mine)["restricted"]
    assert not _reads(engine, t, t.bob, mine) and _reads(engine, t, t.bob, theirs)


def test_undoing_a_move_out_of_my_files_makes_the_item_private_again(
    engine: Engine, owner_engine: Engine, team: Team
) -> None:
    t = team
    with tenant_scope(t.f.tenant), Session(owner_engine) as session:
        team_folder = library.create_folder(session, t.f.project, None, "Team")
        session.commit()
    with person(engine, t, t.alice, personal=True) as session:
        doc = _create(session, t)
    personal = _placement(owner_engine, t, doc).folder_id
    with person(engine, t, t.alice) as session:
        actor = _actor(session, t.alice)
        library.move_items(
            session, t.f.project, [ItemRef("document", doc)], team_folder, actor=actor
        )
        session.commit()
    assert _reads(engine, t, t.bob, doc)
    with person(engine, t, t.alice) as session:
        library.move_items(
            session,
            t.f.project,
            [ItemRef("document", doc)],
            personal,
            actor=_actor(session, t.alice),
        )
        session.commit()
    assert _placement(owner_engine, t, doc).folder_id == personal
    assert not _reads(engine, t, t.bob, doc) and _reads(engine, t, t.alice, doc)


def test_an_owner_without_sharing_permission_cannot_share_outside_the_project(
    engine: Engine, owner_engine: Engine, team: Team
) -> None:
    t = team
    with person(engine, t, t.alice, personal=True) as session:
        doc = _create(session, t)
    with person(engine, t, t.alice) as session:
        state = sharing.sharing_state(session, t.f.project, "document", doc, t.alice)
        for kind in ("guest", "service_account"):
            with pytest.raises(PermissionError):
                sharing.update_sharing(
                    session,
                    t.f.project,
                    "document",
                    doc,
                    t.alice,
                    expected_revision=state["revision"],
                    general_access="restricted",
                    recipients=[
                        {
                            "principal_kind": kind,
                            "principal_id": str(uuid.uuid4()),
                            "role": "viewer",
                        }
                    ],
                )
    with person(engine, t, t.bob) as session:
        # Bob is an editor too, but this is not his item.
        with pytest.raises((DBAPIError, PermissionError)):
            sharing.sharing_state(session, t.f.project, "document", doc, t.bob)


def test_restoring_from_trash_returns_my_files_items_to_my_files(
    engine: Engine, owner_engine: Engine, team: Team
) -> None:
    t = team
    with person(engine, t, t.alice, personal=True) as session:
        seed = _create(session, t)
    personal = _placement(owner_engine, t, seed).folder_id
    with person(engine, t, t.alice) as session:
        actor = _actor(session, t.alice)
        outer = library.create_folder(session, t.f.project, personal, "Outer", actor=actor)
        inner = library.create_folder(session, t.f.project, outer, "Inner", actor=actor)
        session.commit()
    with person(engine, t, t.alice, folder=inner) as session:
        loose = _create(session, t, "Loose")
    with person(engine, t, t.alice, folder=outer) as session:
        nested = _create(session, t, "Nested")
    with person(engine, t, t.alice) as session:
        actor = _actor(session, t.alice)
        inner_batch = library.trash_items(
            session, t.f.project, [ItemRef("folder", inner)], actor=actor
        )
        library.trash_items(session, t.f.project, [ItemRef("folder", outer)], actor=actor)
        # Restoring the inner folder while its parent is still in the trash.
        library.restore_trash(session, t.f.project, [inner_batch[0].trash_id], actor=actor)
        session.commit()
    with Session(owner_engine) as session:
        parent = session.execute(
            text("SELECT parent_id, owner_user_id FROM asset_folders WHERE id = :f"),
            {"f": inner},
        ).one()
    assert parent == (personal, t.alice)
    assert _sharing(owner_engine, t, loose)["restricted"]
    assert not _reads(engine, t, t.bob, loose) and not _reads(engine, t, t.admin, loose)
    assert not _reads(engine, t, t.bob, nested)


def test_shortcuts_in_my_files_are_hidden_and_only_the_owner_changes_them(
    engine: Engine, owner_engine: Engine, team: Team
) -> None:
    t = team
    with person(engine, t, t.alice, personal=True) as session:
        seed = _create(session, t)
    personal = _placement(owner_engine, t, seed).folder_id
    with tenant_scope(t.f.tenant), Session(owner_engine) as session:
        open_doc = _create(session, t, "Team table")
    with person(engine, t, t.alice) as session:
        shortcut = library.create_shortcut(
            session,
            t.f.project,
            personal,
            "document",
            open_doc,
            "Q3 notes",
            actor=_actor(session, t.alice),
        )
        session.commit()
    for who, visible in ((t.alice, True), (t.bob, False), (t.admin, False)):
        with person(engine, t, who) as session:
            found = session.scalar(
                text("SELECT id FROM asset_shortcuts WHERE id = :s"), {"s": shortcut}
            )
            assert (found is not None) is visible, who
    with Session(owner_engine) as session:
        root = session.execute(
            text("SELECT id FROM asset_folders WHERE project_id = :p AND parent_id IS NULL"),
            {"p": t.f.project},
        ).scalar_one()
    with person(engine, t, t.bob) as session:
        with pytest.raises(LibraryError) as refused:
            library.move_items(
                session,
                t.f.project,
                [ItemRef("shortcut", shortcut)],
                root,
                actor=_actor(session, t.bob),
            )
        assert refused.value.status_code in (403, 404)


def test_shared_with_me_ignores_roles_the_caller_does_not_hold(
    engine: Engine, owner_engine: Engine, team: Team
) -> None:
    t = team
    with person(engine, t, t.alice) as session:
        rows = session.execute(
            text("SELECT * FROM lodge_library_shared_with_me(:p, 100, 0)"), {"p": t.f.project}
        ).all()
    assert rows == []
    other_tenant = uuid.uuid4()
    with (
        tenant_scope(other_tenant),
        principal_scope(AccessPrincipal("user", str(t.alice))),
        Session(engine) as session,
    ):
        assert (
            session.execute(
                text("SELECT * FROM lodge_library_shared_with_me(:p, 100, 0)"),
                {"p": t.f.project},
            ).all()
            == []
        )


def test_my_app_versions_lists_only_my_open_changed_versions(
    engine: Engine, owner_engine: Engine, team: Team
) -> None:
    t = team
    made: dict[str, tuple[uuid.UUID, uuid.UUID]] = {}
    with Session(owner_engine) as session:

        def app(name: str, branch: uuid.UUID | None = None) -> uuid.UUID:
            row = AppWorkspace(
                project_id=t.f.project,
                tenant_id=t.f.tenant,
                project_branch_id=branch,
                name=name,
                created_by=t.alice,
            )
            session.add(row)
            session.flush()
            return row.id

        def version(label: str, owner: uuid.UUID, *, status: str = "active") -> None:
            branch = ProjectBranch(
                project_id=t.f.project,
                tenant_id=t.f.tenant,
                name=label,
                created_by=owner,
                clock_at=datetime.now(timezone.utc),
            )
            session.add(branch)
            session.flush()
            original = app("Pace board")
            with project_branch_scope(branch.id):
                copy = app("Pace board", branch.id)
            # Saving the copy records it as new on the branch; an edit points it at its original.
            session.execute(
                text(
                    "UPDATE project_branch_changes SET logical_resource_id = :original, "
                    "change_type = 'updated' WHERE branch_id = :branch AND resource_id = :copy"
                ),
                {"original": original, "branch": branch.id, "copy": copy},
            )
            session.execute(
                text("UPDATE project_branches SET status = :status WHERE id = :branch"),
                {"status": status, "branch": branch.id},
            )
            made[label] = (original, branch.id)

        version("mine", t.alice)
        version("merged", t.alice, status="merged")
        version("theirs", t.bob)
        session.commit()
    try:
        with person(engine, t, t.alice) as session:
            listed = my_app_versions(session, t.f.project, t.alice)
        assert [(v.app_id, v.branch_id, v.branch_name) for v in listed] == [(*made["mine"], "mine")]
    finally:
        with owner_engine.begin() as connection:
            for table in ("project_branch_changes", "app_workspaces", "project_branches"):
                connection.execute(
                    text(f"DELETE FROM {table} WHERE project_id = :p"), {"p": t.f.project}
                )
