"""An edit whose sheet Lodge may not edit yet is saved, queued, and written once it may.

Editing never breaks while a login lacks the edit permission or needs a
reconnect: the edit is kept in Lodge, held against the value the sheet had,
and queued in the ledger. The scheduler's flush writes it once the login
allows edits, under the same conflict check as any edit, so the sheet and
Lodge never silently disagree.
"""

from __future__ import annotations

from typing import Any

import pytest

from backend.models.connectors.accounts import ConnectorAccount
from backend.models.tables.source_writebacks import (
    STATUS_OVERWRITTEN,
    STATUS_QUEUED,
    STATUS_WRITTEN,
)
from backend.modules.ontology.entity_profiles.ownership import apply_action_writeback
from backend.modules.ontology.source_writeback import plan
from backend.modules.ontology.source_writeback.holds import HOLD_KEY
from backend.modules.ontology.source_writeback.ledger import waiting_places
from backend.modules.ontology.source_writeback.merge_writeback import write_back_waiting_edits
from backend.modules.ontology.source_writeback.readiness import Problem, ReadOnly
from backend.modules.ontology.source_writeback.review import build_review
from backend.modules.ontology.source_writeback.scope import (
    SourceWritebackRefused,
    note_source_edit,
)
from backend.modules.ontology.source_writeback.targets import UNTRACED_REASON
from backend.modules.ontology.source_writeback.verdict import project_edit_locks
from backend.tests.unit.source_writeback import sheet_world
from backend.tests.unit.source_writeback.sheet_world import World, sheet_world_fixture  # noqa: F401

pytestmark = pytest.mark.usefixtures("native_scratch_for_small_tests")

SHEETS_UPDATE = "google_drive.Row.update"


def _login(world: World, actions: list[str], status: str = "active") -> ConnectorAccount:
    login = ConnectorAccount(
        tenant_id=world.project.tenant_id,
        connector_type="google_drive",
        display_name="Google Drive",
        credentials_encrypted="unread",
        allowed_actions=actions,
        audience="tenant",
        status=status,
    )
    world.session.add(login)
    world.connector.account_id = login.id
    world.session.add(world.connector)
    world.session.commit()
    return login


def _seed(world: World, settings: dict[str, Any] | None = None) -> Any:
    values = ["A1", "Tovin Hall", "Logged", "fast"]
    world.sheet.put(3, values)
    world.rows[world.sheet_table.id] = [world.sheet_row(3, values)]
    mapping = sheet_world.mapping(
        world.session, world.project, world.sheet_table, settings=settings
    )
    sheet_world.materialize(world, mapping)
    return mapping


def _edit(world: World, **properties: Any) -> None:
    apply_action_writeback(
        world.session,
        sheet_world.site(world),
        properties=properties,
        authority="system",
        actor_id=None,
        operation_run_id=None,
    )
    world.session.commit()


def _allow(world: World, login: ConnectorAccount) -> None:
    login.allowed_actions = ["read", SHEETS_UPDATE]
    world.session.add(login)
    world.session.commit()


def _open_rows(world: World) -> list[Any]:
    return [
        row for row in world.ledger() if row.status == STATUS_QUEUED and row.resolved_at is None
    ]


def test_an_edit_waiting_on_permission_is_saved_and_queued_not_refused(world: World) -> None:
    _seed(world)
    _login(world, ["read"])

    _edit(world, notes="slow")

    entity = sheet_world.site(world)
    assert entity.properties["notes"] == "slow"
    assert HOLD_KEY in entity.properties
    assert world.sheet.cell(3, "notes") == "fast"
    queued = _open_rows(world)
    assert len(queued) == 1
    assert queued[0].reason == "Lodge can read this sheet but not edit it."
    assert queued[0].location
    assert waiting_places(world.session, [entity.id]) == {"notes": [queued[0].location]}


def test_the_queue_flushes_once_the_login_allows_edits(world: World) -> None:
    _seed(world)
    login = _login(world, ["read"])
    _edit(world, notes="slow")

    assert write_back_waiting_edits(world.session, limit=10) == {"waiting": 1}
    assert world.sheet.cell(3, "notes") == "fast"

    _allow(world, login)
    counts = write_back_waiting_edits(world.session, limit=10)

    assert counts == {"written": 1}
    assert world.sheet.cell(3, "notes") == "slow"
    assert not _open_rows(world)
    assert STATUS_WRITTEN in [row.status for row in world.ledger()]
    assert write_back_waiting_edits(world.session, limit=10) == {}


def test_a_login_to_reconnect_queues_the_edit_too(world: World) -> None:
    _seed(world)
    login = _login(world, ["read", SHEETS_UPDATE], status="revoked")

    _edit(world, notes="slow")
    assert len(_open_rows(world)) == 1

    login.status = "active"
    world.session.add(login)
    world.session.commit()
    assert write_back_waiting_edits(world.session, limit=10) == {"written": 1}
    assert world.sheet.cell(3, "notes") == "slow"


def test_a_sheet_changed_while_queued_is_a_conflict_and_the_sheet_keeps_its_value(
    world: World,
) -> None:
    mapping = _seed(world)
    login = _login(world, ["read"])
    _edit(world, notes="slow")
    changed = ["A1", "Tovin Hall", "Logged", "steady"]
    world.sheet.put(3, changed)

    _allow(world, login)
    counts = write_back_waiting_edits(world.session, limit=10)

    # Refused: the sheet keeps the newer value, nothing is left queued.
    assert counts == {"refused": 1}
    assert world.sheet.cell(3, "notes") == "steady"
    assert not _open_rows(world)
    # The next sync brings the sheet's newer value into Lodge: no drift remains.
    world.rows[world.sheet_table.id] = [world.sheet_row(3, changed)]
    sheet_world.materialize(world, mapping)
    entity = sheet_world.site(world)
    assert entity.properties["notes"] == "steady"
    assert HOLD_KEY not in entity.properties


def test_lodge_edit_wins_overwrites_a_sheet_changed_while_queued(world: World) -> None:
    _seed(world, settings={"conflict": "lodge_wins"})
    login = _login(world, ["read"])
    _edit(world, notes="slow")
    world.sheet.put(3, ["A1", "Tovin Hall", "Logged", "steady"])

    _allow(world, login)
    assert write_back_waiting_edits(world.session, limit=10) == {"written": 1}

    assert world.sheet.cell(3, "notes") == "slow"
    assert STATUS_OVERWRITTEN in [row.status for row in world.ledger()]


@pytest.mark.parametrize(
    ("found", "match"),
    [
        (Problem("Lodge can no longer see this source table.", "review"), "no longer see"),
        (ReadOnly("This field is read-only in the source."), "read-only in the source"),
    ],
)
def test_only_a_setup_step_queues_other_blocks_still_refuse(
    world: World, monkeypatch: pytest.MonkeyPatch, found: Any, match: str
) -> None:
    _seed(world)
    _login(world, ["read"])
    monkeypatch.setattr(plan, "check_target", lambda *args: found)

    with pytest.raises(SourceWritebackRefused, match=match):
        note_source_edit(
            world.session,
            sheet_world.site(world),
            {"notes": "slow"},
            temporal={},
            actor_id=None,
            operation_run_id=None,
        )
    world.session.rollback()
    assert not _open_rows(world)


def test_queued_fields_stay_editable_and_the_review_counts_waiting_edits(world: World) -> None:
    _seed(world)
    _login(world, ["read"])
    _edit(world, notes="slow")

    assert project_edit_locks(world.session, world.project) == {}
    review = build_review(
        world.session,
        world.project.id,
        world.project.tenant_id,
        None,
        scope="project",
        can_configure=True,
    )
    (source,) = review.sources
    assert source.waiting_edits == 1
    assert {field.property: field.queued for field in source.fields} == {
        "notes": True,
        "stage": True,
    }


def test_an_edit_whose_column_is_not_named_yet_waits_for_it(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    _seed(world)
    _login(world, ["read", SHEETS_UPDATE])
    traced = plan.property_sources

    def untraced(*args: Any, **kwargs: Any) -> Any:
        found = traced(*args, **kwargs)
        for sources in found.values():
            for source in sources:
                source.unwritable = UNTRACED_REASON
        return found

    monkeypatch.setattr(plan, "property_sources", untraced)
    _edit(world, notes="slow")

    entity = sheet_world.site(world)
    assert entity.properties["notes"] == "slow"
    assert world.sheet.cell(3, "notes") == "fast"
    assert waiting_places(world.session, [entity.id]) == {"notes": [None]}
    assert write_back_waiting_edits(world.session, limit=10) == {"waiting": 1}

    # Someone names the column: the queued edit reaches the sheet.
    monkeypatch.setattr(plan, "property_sources", traced)
    assert write_back_waiting_edits(world.session, limit=10) == {"written": 1}
    assert world.sheet.cell(3, "notes") == "slow"
    assert not _open_rows(world)


def test_an_unattended_edit_is_flushed_as_unattended_use(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    _seed(world)
    login = _login(world, ["read"])
    note_source_edit(
        world.session,
        sheet_world.site(world),
        {"notes": "slow"},
        temporal={},
        actor_id=None,
        operation_run_id=None,
        background=True,
    )
    world.session.commit()
    assert [row.background for row in _open_rows(world)] == [True]

    seen: list[bool] = []
    from backend.modules.ontology.source_writeback import scope

    original = scope.note_source_edit

    def spy(*args: Any, **kwargs: Any) -> Any:
        seen.append(kwargs["background"])
        return original(*args, **kwargs)

    monkeypatch.setattr(
        "backend.modules.ontology.source_writeback.merge_writeback.note_source_edit", spy
    )
    _allow(world, login)
    write_back_waiting_edits(world.session, limit=10)

    assert seen == [True]
