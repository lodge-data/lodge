"""Lodge edits of values read from a Google Sheet reach the sheet cell, and stay.

Each test edits a site the way a governed operation does
(``apply_action_writeback``) and checks three things: what the sheet now
shows, what Lodge shows, and the ``source_writebacks`` record of the attempt.
"""

from __future__ import annotations

from typing import Any

import pytest
from sqlmodel import select

from backend.models.knowledge.entity_timeseries_observations import EntityTimeSeriesObservation
from backend.models.tables.source_writebacks import (
    STATUS_CONFLICT_REFUSED,
    STATUS_OVERWRITTEN,
    STATUS_REFUSED,
    STATUS_WRITTEN,
)
from backend.modules.ontology.entity_profiles.ownership import apply_action_writeback
from backend.modules.ontology.source_writeback.holds import HOLD_KEY, snapshot
from backend.modules.ontology.source_writeback.scope import (
    SourceWritebackRefused,
    note_source_edit,
    source_writeback_scope,
)
from backend.tests.unit.source_writeback import sheet_world
from backend.tests.unit.source_writeback.sheet_world import World, sheet_world_fixture  # noqa: F401

pytestmark = pytest.mark.usefixtures("native_scratch_for_small_tests")


def _seed(world: World, *, stage: str = "Logged", settings: dict[str, Any] | None = None) -> Any:
    values = ["A1", "Tovin Hall", stage, "fast"]
    world.sheet.put(3, values)
    world.rows[world.sheet_table.id] = [world.sheet_row(3, values)]
    mapping = sheet_world.mapping(
        world.session, world.project, world.sheet_table, settings=settings
    )
    sheet_world.materialize(world, mapping)
    return mapping


def _edit(world: World, **properties: Any) -> None:
    # Sent when the scope closes, as a run's writes are.
    with source_writeback_scope(world.session):
        apply_action_writeback(
            world.session,
            sheet_world.site(world),
            properties=properties,
            authority="system",
            actor_id=None,
            operation_run_id=None,
        )
    world.session.commit()


def _refused(world: World, match: str, **properties: Any) -> None:
    """The edit is refused with ``match`` in the reason, and nothing changes anywhere."""
    with pytest.raises(SourceWritebackRefused, match=match):
        _edit(world, **properties)
    world.session.rollback()
    assert not world.sheet.batches
    assert sheet_world.site(world).properties["stage"] == "Logged"


def _resync(world: World, mapping: Any) -> None:
    """The next sync: the synced table now holds what the sheet shows."""
    values = [world.sheet.cell(3, column) for column in sheet_world.SHEET_COLUMNS]
    world.rows[world.sheet_table.id] = [world.sheet_row(3, values)]
    sheet_world.materialize(world, mapping)


def _stage_history(world: World) -> list[str]:
    entity = sheet_world.site(world)
    rows = world.session.exec(
        select(EntityTimeSeriesObservation).where(
            EntityTimeSeriesObservation.entity_id == entity.id,
            EntityTimeSeriesObservation.property_name == "stage",
        )
    ).all()
    return [row.value for row in sorted(rows, key=lambda row: row.observed_at)]


def test_a_dated_edit_is_written_to_its_sheet_cell_and_survives_the_next_sync(world: World) -> None:
    mapping = _seed(world)

    _edit(world, stage="Scheduled")

    assert world.sheet.cell(3, "stage") == "Scheduled"
    assert sheet_world.site(world).properties["stage"] == "Scheduled"
    assert [row.status for row in world.ledger()] == [STATUS_WRITTEN]
    assert world.ledger()[0].location == "Pipeline / Pipeline, cell C3"
    _resync(world, mapping)
    entity = sheet_world.site(world)
    assert entity.properties["stage"] == "Scheduled"
    assert HOLD_KEY not in entity.properties


def test_a_rerun_over_the_old_snapshot_keeps_the_newer_lodge_edit(world: World) -> None:
    """A temporal stage with no time-series definition."""
    mapping = _seed(world)
    _edit(world, stage="Scheduled")

    # The synced table still holds the value from before the edit.
    sheet_world.materialize(world, mapping)

    entity = sheet_world.site(world)
    assert entity.properties["stage"] == "Scheduled"
    held = entity.properties[HOLD_KEY]
    assert "Logged" not in str(held) and "Scheduled" not in str(held)
    assert snapshot(held, "stage", mapping.id)["baseline"] == "Logged"


def test_a_source_change_after_a_written_edit_wins_and_is_kept_in_history(world: World) -> None:
    mapping = _seed(world)
    _edit(world, stage="Scheduled")
    world.sheet.put(3, ["A1", "Tovin Hall", "Closed", "fast"])

    _resync(world, mapping)

    entity = sheet_world.site(world)
    assert entity.properties["stage"] == "Closed"
    assert HOLD_KEY not in entity.properties
    assert _stage_history(world)[-2:] == ["Scheduled", "Closed"]


def test_a_flat_edit_is_written_and_a_later_source_change_replaces_it(world: World) -> None:
    mapping = _seed(world)
    _edit(world, notes="injured")
    assert world.sheet.cell(3, "notes") == "injured"
    world.sheet.put(3, ["A1", "Tovin Hall", "Logged", "recovered"])

    _resync(world, mapping)

    assert sheet_world.site(world).properties["notes"] == "recovered"


def test_a_changed_source_cell_refuses_the_edit_and_shows_both_values(world: World) -> None:
    _seed(world)
    world.sheet.put(3, ["A1", "Tovin Hall", "Ready to close", "fast"])

    with pytest.raises(SourceWritebackRefused) as refused:
        _edit(world, stage="Scheduled")

    assert "Ready to close" in str(refused.value)
    assert "Scheduled" in str(refused.value)
    assert world.sheet.cell(3, "stage") == "Ready to close"
    assert world.sheet.batches == []
    record = next(row for row in world.ledger() if row.status == STATUS_CONFLICT_REFUSED)
    assert record.source_current_value == "Ready to close"
    assert record.lodge_value == "Scheduled"
    # The refused edit's transaction is discarded: Lodge keeps the source value.
    world.session.rollback()
    assert sheet_world.site(world).properties["stage"] == "Logged"


def test_lodge_edit_wins_overwrites_and_keeps_the_source_value_in_history(world: World) -> None:
    _seed(world, settings={"conflict": "lodge_wins"})
    world.sheet.put(3, ["A1", "Tovin Hall", "Ready to close", "fast"])

    _edit(world, stage="Scheduled")

    assert world.sheet.cell(3, "stage") == "Scheduled"
    assert [row.status for row in world.ledger()] == [STATUS_OVERWRITTEN]
    assert "Ready to close" in _stage_history(world)
    assert sheet_world.site(world).properties["stage"] == "Scheduled"


def test_a_moved_row_is_never_overwritten_even_when_lodge_edits_win(world: World) -> None:
    _seed(world, settings={"conflict": "lodge_wins"})
    # A row was inserted above: row 3 now holds another site.
    world.sheet.put(3, ["B7", "Other Person", "Logged", "slow"])

    with pytest.raises(SourceWritebackRefused):
        _edit(world, stage="Scheduled")

    world.session.rollback()
    assert world.sheet.cell(3, "stage") == "Logged"


def test_a_connection_that_refuses_the_write_refuses_the_edit(world: World) -> None:
    from backend.core.connectors.writers import ConnectorWriteError

    _seed(world)
    world.sheet.refuse = ConnectorWriteError(
        "This connection is not allowed to update Row records.", status_code=403
    )

    _refused(world, "not allowed", stage="Scheduled")


def test_a_refused_send_is_recorded_in_the_ledger(world: World) -> None:
    from backend.core.connectors.writers import ConnectorWriteError

    _seed(world)
    world.sheet.refuse = ConnectorWriteError("Sign in again.", status_code=401)

    with pytest.raises(SourceWritebackRefused):
        _edit(world, stage="Scheduled")

    assert any(row.status == STATUS_REFUSED for row in world.ledger())


def test_legacy_unwritable_setting_is_ignored_and_the_edit_still_refused(world: World) -> None:
    from backend.core.connectors.writers import ConnectorWriteError

    _seed(world, settings={"unwritable": "flag"})
    world.sheet.refuse = ConnectorWriteError("Sign in again.", status_code=401)

    _refused(world, "Sign in again", stage="Scheduled")


def test_a_connector_without_a_row_writer_refuses_the_edit_with_the_reason(world: World) -> None:
    world.connector.connector_type = "slack"
    world.session.add(world.connector)
    world.session.commit()
    _seed(world)

    _refused(world, "cannot edit one synced record", stage="Scheduled")


def test_retrying_the_same_edit_writes_once(world: World) -> None:
    _seed(world)
    entity = sheet_world.site(world)

    for _attempt in range(2):
        note_source_edit(
            world.session,
            entity,
            {"notes": "injured"},
            temporal={},
            actor_id=None,
            operation_run_id=None,
            request_key="edit-1",
        )

    assert world.sheet.cell(3, "notes") == "injured"
    assert len(world.sheet.batches) == 1


def test_a_new_request_for_a_value_already_written_is_not_a_conflict(world: World) -> None:
    _seed(world)
    entity = sheet_world.site(world)
    for key in ("edit-1", "edit-2"):
        outcomes = note_source_edit(
            world.session,
            entity,
            {"notes": "injured"},
            temporal={},
            actor_id=None,
            operation_run_id=None,
            request_key=key,
        )

    assert [item["status"] for item in outcomes] == [STATUS_WRITTEN]
    assert len(world.sheet.batches) == 1


def test_a_run_whose_later_effect_fails_writes_nothing(world: World) -> None:
    _seed(world)
    entity = sheet_world.site(world)

    with pytest.raises(RuntimeError), source_writeback_scope(world.session):
        note_source_edit(
            world.session,
            entity,
            {"notes": "injured"},
            temporal={},
            actor_id=None,
            operation_run_id=None,
        )
        raise RuntimeError("a later effect failed")

    assert world.sheet.batches == []


def test_a_run_writes_once_every_effect_succeeded_and_reports_it(world: World) -> None:
    _seed(world)
    entity = sheet_world.site(world)

    with source_writeback_scope(world.session) as pending:
        note_source_edit(
            world.session,
            entity,
            {"notes": "first"},
            temporal={},
            actor_id=None,
            operation_run_id=None,
        )
        note_source_edit(
            world.session,
            entity,
            {"notes": "final"},
            temporal={},
            actor_id=None,
            operation_run_id=None,
        )
        assert world.sheet.batches == []

    assert world.sheet.cell(3, "notes") == "final"
    assert len(world.sheet.batches) == 1
    assert [item["status"] for item in pending.outcomes] == [STATUS_WRITTEN]


def test_lodge_wins_preserves_sheet_formulas(world: World, monkeypatch: Any) -> None:
    _seed(world, settings={"conflict": "lodge_wins"})
    payload = world.sheet.payload(3)
    values = payload["sheets"][0]["data"][0]["rowData"][0]["values"]
    values[2]["userEnteredValue"] = {"formulaValue": '=IF(A3="", "", "Logged")'}
    monkeypatch.setattr(world.sheet, "payload", lambda row: payload)

    _refused(world, "formula", stage="Scheduled")


@pytest.mark.parametrize("next_stage", ["Closed", "Logged"])
def test_second_move_before_sync_uses_the_last_written_stage(world: World, next_stage: str) -> None:
    mapping = _seed(world)
    _edit(world, stage="Scheduled")
    _edit(world, stage=next_stage)

    assert world.sheet.cell(3, "stage") == next_stage
    assert len(world.sheet.batches) == 2
    _resync(world, mapping)
    assert sheet_world.site(world).properties["stage"] == next_stage


def test_replaced_sheet_with_the_same_title_is_not_edited(world: World, monkeypatch: Any) -> None:
    _seed(world, settings={"conflict": "lodge_wins"})
    payload = world.sheet.payload(3)
    payload["sheets"][0]["properties"]["sheetId"] += 1
    monkeypatch.setattr(world.sheet, "payload", lambda row: payload)
    _refused(world, "replaced", stage="Scheduled")


def test_too_many_matching_rows_never_writes_a_partial_set(world: World, monkeypatch: Any) -> None:
    _seed(world)
    monkeypatch.setattr(sheet_world.cells, "MAX_MAPPING_ROWS", 0)
    _refused(world, "Narrow the mapping", stage="Scheduled")


def test_editing_two_fields_of_one_sheet_row_preserves_identity_checks(world: World) -> None:
    mapping = _seed(world)
    _edit(world, stage="Scheduled", notes="called")
    assert world.sheet.cell(3, "stage") == "Scheduled"
    assert world.sheet.cell(3, "notes") == "called"
    _resync(world, mapping)
    assert HOLD_KEY not in sheet_world.site(world).properties


def test_a_later_effect_conflict_restores_the_earlier_write(world: World) -> None:
    rows = [["A1", "Tovin Hall", "Logged", "fast"], ["B2", "Linden Hall", "Logged", "tall"]]
    for row, values in enumerate(rows, start=3):
        world.sheet.put(row, values)
    world.rows[world.sheet_table.id] = [
        world.sheet_row(row, values) for row, values in enumerate(rows, start=3)
    ]
    mapping = sheet_world.mapping(world.session, world.project, world.sheet_table)
    sheet_world.materialize(world, mapping)
    first = sheet_world.site(world, "Tovin")
    second = sheet_world.site(world, "Linden")
    world.sheet.put(4, ["B2", "Linden Hall", "Ready to close", "tall"])
    with pytest.raises(SourceWritebackRefused), source_writeback_scope(world.session):
        for entity in (first, second):
            note_source_edit(
                world.session,
                entity,
                {"stage": "Scheduled"},
                temporal={},
                actor_id=None,
                operation_run_id=None,
            )

    assert len(world.sheet.batches) == 2
    assert world.sheet.cell(3, "stage") == "Logged"
    assert world.sheet.cell(4, "stage") == "Ready to close"
