"""Outputs made from a restricted item follow the item's audience when it opens and closes.

A pipeline output's receipt, like any derived record, carries the requirement
its source had when the output was made: the source's own sharing key. Opening
the source must give that key to the source's new audience instead of leaving
it with no holder, and restricting the source again must take it back.
"""

from __future__ import annotations

import uuid
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlmodel import Session

from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.modules.library import operations as library
from backend.modules.library.operations import ItemRef
from backend.modules.permissions.data_access import rule_store, sharing
from backend.modules.permissions.data_access.authority import Actor
from backend.modules.permissions.data_access.rule_store import RuleError
from backend.modules.permissions.data_access.store import replace_principal_grants
from backend.tests.integration.apps.test_library_my_files import (
    Team,
    _actor,
    _create,
    _drain,
    _placement,
    _reads,
    _sharing,
    person,
)
from backend.tests.integration.apps.test_library_my_files import team as team
from backend.tests.support.data_access import access_fixture as access_fixture

pytestmark = pytest.mark.integration

_BACKFILL = Path(__file__).parents[3] / "migrations" / "sql" / "0858_sharing_open_backfill.sql"


@pytest.fixture
def reader(owner_engine: Engine, team: Team) -> Team:
    """Bob only views the project: a plain project reader."""
    with Session(owner_engine) as session:
        session.execute(
            text(
                "UPDATE project_members SET role_id = (SELECT id FROM role_definitions "
                "WHERE builtin AND key = 'viewer' AND scope = 'project' AND tenant_id IS NULL) "
                "WHERE project_id = :p AND user_id = :u"
            ),
            {"p": team.f.project, "u": team.bob},
        )
        session.commit()
    return team


def _team_folder(owner_engine: Engine, t: Team) -> uuid.UUID:
    with tenant_scope(t.f.tenant), Session(owner_engine) as session:
        folder = library.create_folder(session, t.f.project, None, "Team")
        session.commit()
        return folder


def _derive(owner_engine: Engine, t: Team, source: uuid.UUID, output: uuid.UUID) -> uuid.UUID:
    """Stamp `output` with the requirement `source` has now, as a run's receipt does."""
    receipt = uuid.uuid4()
    with Session(owner_engine) as session:
        requirement = session.execute(
            text(
                "SELECT c.tuple_id FROM access_requirement_contributions c "
                "JOIN lodge_private.sharing_source(:p, 'document', :d) s "
                "ON c.source_id = s.source_id AND c.target_id = s.logical_id "
                "WHERE c.project_id = :p AND c.source_kind = 'direct'"
            ),
            {"p": t.f.project, "d": source},
        ).scalar_one()
        session.execute(
            text(
                "SELECT lodge_set_access_contributions(:p, 'direct', :receipt, jsonb_build_array("
                "jsonb_build_object('target_kind', 'document', 'target_id', CAST(:o AS uuid), "
                "'tuple_id', CAST(:t AS uuid))))"
            ),
            {"p": t.f.project, "receipt": receipt, "o": output, "t": requirement},
        )
        session.commit()
    return requirement


def _open_rule(owner_engine: Engine, t: Team, source: uuid.UUID):
    with Session(owner_engine) as session:
        return session.execute(
            text(
                "SELECT r.id, r.name, r.definition, r.version, r.applied_version "
                "FROM access_rules r JOIN lodge_private.sharing_source(:p, 'document', :d) s "
                "ON r.managed_for = 'sharing:' || s.source_id::text || :suffix "
                "WHERE r.project_id = :p"
            ),
            {"p": t.f.project, "d": source, "suffix": ":project"},
        ).one_or_none()


def _share(engine: Engine, t: Team, doc: uuid.UUID, general_access: str, recipients=()):
    with (
        tenant_scope(t.f.tenant),
        principal_scope(AccessPrincipal("user", str(t.admin))),
        Session(engine) as session,
    ):
        state = sharing.sharing_state(session, t.f.project, "document", doc, t.admin)
        result = sharing.update_sharing(
            session,
            t.f.project,
            "document",
            doc,
            t.admin,
            expected_revision=state["revision"],
            general_access=general_access,
            recipients=list(recipients),
        )
        session.commit()
        return result


def _run_backfill(session: Session) -> None:
    """Run the backfill exactly as the migration sends it: without bind parameters."""
    session.connection().execution_options(no_parameters=True).exec_driver_sql(
        _BACKFILL.read_text()
    )


def _queued_sharing_jobs(owner_engine: Engine, t: Team) -> int:
    with Session(owner_engine) as session:
        return session.execute(
            text(
                "SELECT count(*) FROM access_work WHERE project_id = :p "
                "AND kind = 'sharing_apply' AND status = 'queued'"
            ),
            {"p": t.f.project},
        ).scalar_one()


def _move(engine: Engine, t: Team, doc: uuid.UUID, folder: uuid.UUID) -> None:
    with person(engine, t, t.alice) as session:
        library.move_items(
            session, t.f.project, [ItemRef("document", doc)], folder, actor=_actor(session, t.alice)
        )
        session.commit()


def test_opening_through_sharing_opens_outputs_and_restricting_closes_them(
    engine: Engine, owner_engine: Engine, reader: Team, monkeypatch: pytest.MonkeyPatch
) -> None:
    t = reader
    folder = _team_folder(owner_engine, t)
    # The administrator stays a recipient: opening the Share dialog requires reading the item.
    alice_views = [
        {"principal_kind": "user", "principal_id": str(who), "role": "viewer"}
        for who in (t.admin, t.alice)
    ]
    with person(engine, t, t.alice, folder=folder) as session:
        source = _create(session, t, "NOAA stations")
        output = _create(session, t, "Station table")
    _share(engine, t, source, "restricted", alice_views)
    _drain(owner_engine, monkeypatch)
    _derive(owner_engine, t, source, output)
    assert _reads(engine, t, t.alice, output) and not _reads(engine, t, t.bob, output)

    viewed = _share(engine, t, source, "project_view")
    assert viewed["general_access"] == "project_view" and viewed["recipients"] == []
    opened = _open_rule(owner_engine, t, source)
    assert opened is not None and opened.name == "Open to everyone in the project"
    assert opened.definition["selector"] == {
        "source": "capability",
        "required_capability": "project.read",
    }
    _drain(owner_engine, monkeypatch)
    assert _reads(engine, t, t.bob, source)
    assert _reads(engine, t, t.bob, output), "A project reader opens what the open item made"
    assert _reads(engine, t, t.alice, output) and _reads(engine, t, t.admin, output)
    assert _open_rule(owner_engine, t, source).applied_version == opened.version

    # Naming an editor keeps the item open; the dialog lists only the editor.
    alice_edits = [{"principal_kind": "user", "principal_id": str(t.alice), "role": "editor"}]
    edited = _share(engine, t, source, "project_view", alice_edits)
    assert edited["general_access"] == "project_view"
    assert [(r["principal_id"], r["role"]) for r in edited["recipients"]] == [
        (str(t.alice), "editor")
    ]
    # The opened rule survives the re-save, so readers keep access while it applies.
    assert _open_rule(owner_engine, t, source).id == opened.id
    assert _reads(engine, t, t.bob, output)
    _drain(owner_engine, monkeypatch)
    # Re-saving an open item whose rules are all given out queues no job.
    _share(engine, t, source, "project_view", alice_edits)
    _drain(owner_engine, monkeypatch)
    _share(engine, t, source, "project_view")
    _drain(owner_engine, monkeypatch)
    _share(engine, t, source, "project_view")
    assert _queued_sharing_jobs(owner_engine, t) == 0
    assert _open_rule(owner_engine, t, source).id == opened.id
    everyone = _share(engine, t, source, "project_edit")
    assert everyone["general_access"] == "project_edit" and everyone["recipients"] == []
    assert _open_rule(owner_engine, t, source).id == opened.id
    _drain(owner_engine, monkeypatch)
    assert _reads(engine, t, t.bob, output)

    with tenant_scope(t.f.tenant), Session(owner_engine) as session:
        actor = Actor(user_id=t.admin, administrator=True)
        with pytest.raises(RuleError):
            rule_store.update_rule(
                session, t.f.project, actor, opened.id, expected_version=opened.version
            )
        with pytest.raises(RuleError):
            rule_store.delete_rule(session, t.f.project, actor, opened.id)

    _share(engine, t, source, "restricted", alice_views)
    assert _open_rule(owner_engine, t, source) is None
    assert not _reads(engine, t, t.bob, output), "Restricting the source closes its outputs"
    assert not _reads(engine, t, t.bob, source)
    _drain(owner_engine, monkeypatch)
    assert _reads(engine, t, t.alice, output) and not _reads(engine, t, t.bob, output)
    assert sorted(r["principal_id"] for r in _sharing(owner_engine, t, source)["recipients"]) == (
        sorted([str(t.admin), str(t.alice)])
    )


def test_moving_out_of_my_files_opens_outputs_and_moving_back_closes_them(
    engine: Engine, owner_engine: Engine, reader: Team, monkeypatch: pytest.MonkeyPatch
) -> None:
    t = reader
    folder = _team_folder(owner_engine, t)
    with person(engine, t, t.alice, personal=True) as session:
        source = _create(session, t, "NOAA stations")
    personal = _placement(owner_engine, t, source).folder_id
    with person(engine, t, t.alice, folder=folder) as session:
        output = _create(session, t, "Station table")
    _derive(owner_engine, t, source, output)
    assert _reads(engine, t, t.alice, output) and not _reads(engine, t, t.bob, output)

    _move(engine, t, source, folder)
    state = _sharing(owner_engine, t, source)
    assert state["general_access"] == "project_edit" and state["recipients"] == []
    opened = _open_rule(owner_engine, t, source)
    assert opened is not None and opened.applied_version < opened.version
    _drain(owner_engine, monkeypatch)
    assert _reads(engine, t, t.bob, source)
    assert _reads(engine, t, t.bob, output), "Leaving My files opens what the item made"
    assert _reads(engine, t, t.alice, output), "The owner keeps what their item made"
    assert _open_rule(owner_engine, t, source).applied_version == opened.version

    _move(engine, t, source, personal)
    assert _open_rule(owner_engine, t, source) is None
    assert not _reads(engine, t, t.bob, source)
    assert not _reads(engine, t, t.bob, output), "Moving back into My files closes its outputs"
    assert _reads(engine, t, t.alice, source) and _reads(engine, t, t.alice, output)
    assert [r["principal_id"] for r in _sharing(owner_engine, t, source)["recipients"]] == [
        str(t.alice)
    ]


def test_moving_a_folder_out_of_my_files_opens_its_items_outputs(
    engine: Engine, owner_engine: Engine, reader: Team, monkeypatch: pytest.MonkeyPatch
) -> None:
    t = reader
    team_folder = _team_folder(owner_engine, t)
    with person(engine, t, t.alice, personal=True) as session:
        seed = _create(session, t, "Seed")
    personal = _placement(owner_engine, t, seed).folder_id
    with person(engine, t, t.alice) as session:
        drafts = library.create_folder(
            session, t.f.project, personal, "Drafts", actor=_actor(session, t.alice)
        )
        session.commit()
    with person(engine, t, t.alice, folder=drafts) as session:
        source = _create(session, t, "NOAA stations")
    with person(engine, t, t.alice, folder=team_folder) as session:
        output = _create(session, t, "Station table")
    _derive(owner_engine, t, source, output)
    assert not _reads(engine, t, t.bob, output)

    with person(engine, t, t.alice) as session:
        library.move_items(
            session,
            t.f.project,
            [ItemRef("folder", drafts)],
            team_folder,
            actor=_actor(session, t.alice),
        )
        session.commit()
    opened = _open_rule(owner_engine, t, source)
    assert opened is not None and opened.name == "Open to everyone in the project"
    _drain(owner_engine, monkeypatch)
    assert _reads(engine, t, t.bob, output), "A folder leaving My files opens its items' outputs"

    with person(engine, t, t.alice) as session:
        library.move_items(
            session,
            t.f.project,
            [ItemRef("folder", drafts)],
            personal,
            actor=_actor(session, t.alice),
        )
        session.commit()
    assert _open_rule(owner_engine, t, source) is None
    assert not _reads(engine, t, t.bob, output), "Moving the folder back closes them again"


def test_a_departed_members_outputs_open_only_to_administrators(
    engine: Engine, owner_engine: Engine, reader: Team, monkeypatch: pytest.MonkeyPatch
) -> None:
    t = reader
    folder = _team_folder(owner_engine, t)
    with person(engine, t, t.alice, personal=True) as session:
        source = _create(session, t, "NOAA stations")
    with person(engine, t, t.alice, folder=folder) as session:
        output = _create(session, t, "Station table")
    _derive(owner_engine, t, source, output)
    with Session(owner_engine) as session:
        session.execute(text("UPDATE users SET is_active = false WHERE id = :u"), {"u": t.alice})
        session.commit()
    _drain(owner_engine, monkeypatch)
    opened = _open_rule(owner_engine, t, source)
    assert opened is not None and opened.name == "Open to project administrators"
    assert opened.definition["selector"]["required_capability"] == "project.member.manage"
    _drain(owner_engine, monkeypatch)
    assert _reads(engine, t, t.admin, source) and _reads(engine, t, t.admin, output)
    assert not _reads(engine, t, t.bob, source) and not _reads(engine, t, t.bob, output)


def test_backfill_gives_items_opened_earlier_to_their_audience(
    engine: Engine, owner_engine: Engine, reader: Team, monkeypatch: pytest.MonkeyPatch
) -> None:
    t = reader
    folder = _team_folder(owner_engine, t)
    with person(engine, t, t.alice, personal=True) as session:
        source = _create(session, t, "NOAA stations")
        unused = _create(session, t, "Scratch")
    with person(engine, t, t.alice, folder=folder) as session:
        output = _create(session, t, "Station table")
    _derive(owner_engine, t, source, output)
    _move(engine, t, source, folder)
    _move(engine, t, unused, folder)
    # The state items opened before 0858 were left in: no holder of their key.
    with Session(owner_engine) as session:
        session.execute(
            text("DELETE FROM access_rules WHERE project_id = :p AND managed_for LIKE :opened"),
            {"p": t.f.project, "opened": "sharing:%:project"},
        )
        session.execute(
            text("DELETE FROM access_work WHERE project_id = :p AND kind = 'principal'"),
            {"p": t.f.project},
        )
        session.commit()
    _drain(owner_engine, monkeypatch)
    assert not _reads(engine, t, t.alice, output) and not _reads(engine, t, t.bob, output)

    with Session(owner_engine) as session:
        _run_backfill(session)
        session.commit()
        queued = session.execute(
            text(
                "SELECT count(*) FROM access_work WHERE project_id = :p "
                "AND kind = 'principal' AND status = 'queued'"
            ),
            {"p": t.f.project},
        ).scalar_one()
    assert queued == 1
    assert _open_rule(owner_engine, t, source) is not None
    assert _open_rule(owner_engine, t, unused) is None, "A key nothing requires stays unheld"
    _drain(owner_engine, monkeypatch)
    assert _reads(engine, t, t.alice, output) and _reads(engine, t, t.bob, output)
    assert _sharing(owner_engine, t, source)["recipients"] == []

    with Session(owner_engine) as session:
        _run_backfill(session)
        session.commit()
        rules = session.execute(
            text(
                "SELECT count(*) FROM access_rules WHERE project_id = :p "
                "AND managed_for LIKE :opened"
            ),
            {"p": t.f.project, "opened": "sharing:%:project"},
        ).scalar_one()
    assert rules == 1, "The backfill is idempotent"


def _restricted_folder(owner_engine: Engine, t: Team, name: str = "HR") -> uuid.UUID:
    folder = _team_folder(owner_engine, t)
    _restrict_folder(owner_engine, t, folder)
    with Session(owner_engine) as session:
        session.execute(
            text("UPDATE asset_folders SET name = :n WHERE id = :f"), {"n": name, "f": folder}
        )
        session.commit()
    return folder


def _restrict_folder(owner_engine: Engine, t: Team, folder: uuid.UUID) -> None:
    with tenant_scope(t.f.tenant), Session(owner_engine) as session:
        library.set_folder_access(
            session,
            t.f.project,
            folder,
            scopes=[{"dimension_id": str(t.f.dimension), "acceptable_keys": [str(t.f.first)]}],
            markings=[],
        )
        session.commit()


def _system_move(owner_engine: Engine, t: Team, doc: uuid.UUID, folder: uuid.UUID) -> None:
    with tenant_scope(t.f.tenant), Session(owner_engine) as session:
        library.move_items(session, t.f.project, [ItemRef("document", doc)], folder)
        session.commit()


def test_opening_inside_a_restricted_folder_keeps_outputs_closed(
    engine: Engine, owner_engine: Engine, reader: Team, monkeypatch: pytest.MonkeyPatch
) -> None:
    t = reader
    open_folder = _team_folder(owner_engine, t)
    restricted = _restricted_folder(owner_engine, t)
    with person(engine, t, t.alice, personal=True) as session:
        source = _create(session, t, "Salaries")
    with person(engine, t, t.alice, folder=open_folder) as session:
        output = _create(session, t, "Salary summary")
    _derive(owner_engine, t, source, output)

    _system_move(owner_engine, t, source, restricted)
    assert _open_rule(owner_engine, t, source) is None, "A restricted folder holds the key back"
    _drain(owner_engine, monkeypatch)
    assert not _reads(engine, t, t.bob, output), "Outputs never reach past the item's folder"

    # The administrator holds the folder's key, so they may open the dialog.
    with tenant_scope(t.f.tenant), Session(owner_engine) as session:
        replace_principal_grants(
            session,
            t.f.project,
            AccessPrincipal("user", str(t.admin)),
            source_kind="direct",
            source_id=uuid.uuid4(),
            key_ids=[t.f.first],
        )
        session.commit()
    assert _sharing(owner_engine, t, source)["general_access"] == "project_edit"
    _share(
        engine,
        t,
        source,
        "restricted",
        [{"principal_kind": "user", "principal_id": str(t.admin), "role": "viewer"}],
    )
    _drain(owner_engine, monkeypatch)
    _share(engine, t, source, "project_view")
    assert _open_rule(owner_engine, t, source) is None, "Opening through sharing obeys the folder"
    _drain(owner_engine, monkeypatch)
    assert not _reads(engine, t, t.bob, output)


def test_moving_an_opened_item_into_a_restricted_folder_withdraws_its_open_rule(
    engine: Engine, owner_engine: Engine, reader: Team, monkeypatch: pytest.MonkeyPatch
) -> None:
    t = reader
    open_folder = _team_folder(owner_engine, t)
    restricted = _restricted_folder(owner_engine, t)
    with person(engine, t, t.alice, personal=True) as session:
        source = _create(session, t, "Salaries")
    with person(engine, t, t.alice, folder=open_folder) as session:
        output = _create(session, t, "Salary summary")
    _derive(owner_engine, t, source, output)
    _system_move(owner_engine, t, source, open_folder)
    _drain(owner_engine, monkeypatch)
    assert _open_rule(owner_engine, t, source) is not None
    assert _reads(engine, t, t.bob, output)

    _system_move(owner_engine, t, source, restricted)
    assert _open_rule(owner_engine, t, source) is None, "The move withdraws the open rule"
    assert not _reads(engine, t, t.bob, output), "Withdrawal closes outputs without a refresh"

    _system_move(owner_engine, t, source, open_folder)
    assert _open_rule(owner_engine, t, source) is not None
    _drain(owner_engine, monkeypatch)
    assert _reads(engine, t, t.bob, output), "Moving back out reopens its outputs"

    _restrict_folder(owner_engine, t, open_folder)
    assert _open_rule(owner_engine, t, source) is None, "Restricting its folder withdraws it too"
    assert not _reads(engine, t, t.bob, output)


def test_backfill_skips_items_in_restricted_folders(
    engine: Engine, owner_engine: Engine, reader: Team, monkeypatch: pytest.MonkeyPatch
) -> None:
    t = reader
    open_folder = _team_folder(owner_engine, t)
    restricted = _restricted_folder(owner_engine, t)
    with person(engine, t, t.alice, personal=True) as session:
        visible = _create(session, t, "NOAA stations")
        hidden = _create(session, t, "Salaries")
    with person(engine, t, t.alice, folder=open_folder) as session:
        visible_output = _create(session, t, "Station table")
        hidden_output = _create(session, t, "Salary summary")
    _derive(owner_engine, t, visible, visible_output)
    _derive(owner_engine, t, hidden, hidden_output)
    _system_move(owner_engine, t, visible, open_folder)
    _system_move(owner_engine, t, hidden, restricted)
    with Session(owner_engine) as session:
        session.execute(
            text("DELETE FROM access_rules WHERE project_id = :p AND managed_for LIKE :opened"),
            {"p": t.f.project, "opened": "sharing:%:project"},
        )
        session.commit()

    with Session(owner_engine) as session:
        _run_backfill(session)
        session.commit()
    assert _open_rule(owner_engine, t, visible) is not None
    assert _open_rule(owner_engine, t, hidden) is None, "A restricted folder's item stays closed"
    _drain(owner_engine, monkeypatch)
    assert _reads(engine, t, t.bob, visible_output)
    assert not _reads(engine, t, t.bob, hidden_output)
