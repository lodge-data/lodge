"""Write-back through a transform: lineage finds the sheet cell, a declared map writes it.

A sheet tab is synced, a transform rewrites its stage
labels ("Work Scoped" becomes "Scoped"), and the mapping reads the
transform's table. Lodge follows the stored row lineage to the sheet row and
writes the declared source form of the new value; without a value map for a
rewritten value it refuses the edit and says what is missing.
"""

from __future__ import annotations

from typing import Any

import pytest

from backend.core.tables.ingestion.column_schema import (
    INTERNAL_ROW_ID_COLUMN,
    INTERNAL_ROW_SOURCES_COLUMN,
)
from backend.models.tables.source_writebacks import STATUS_WRITTEN
from backend.modules.ontology.entity_profiles.ownership import apply_action_writeback
from backend.modules.ontology.source_writeback.execute import SourceWritebackRefused
from backend.modules.ontology.source_writeback.suggest import suggest_sources
from backend.tests.unit.source_writeback import sheet_world
from backend.tests.unit.source_writeback.sheet_world import World, sheet_world_fixture  # noqa: F401

pytestmark = pytest.mark.usefixtures("native_scratch_for_small_tests")

STAGES = {
    "Scoped": "Work Scoped",
    "Logged": "Logged",
    "Scheduled": "Scheduled",
    "Ready to close": "Ready to Close",
}


def _derived(world: World, settings_for: Any = None) -> Any:
    sheet_values = ["A1", "Tovin Hall", "Work Scoped", "fast"]
    other_values = ["A2", "Anders Hall", "Ready to Close", "tall"]
    world.sheet.put(3, sheet_values)
    world.sheet.put(4, other_values)
    world.rows[world.sheet_table.id] = [
        world.sheet_row(3, sheet_values),
        world.sheet_row(4, other_values),
    ]
    derived = sheet_world.table(
        world.session,
        world.project,
        "Sites",
        sheet_world.SHEET_COLUMNS,
        connector=None,
        source_path="transform://sites",
    )
    world.rows[derived.id] = [
        {
            INTERNAL_ROW_ID_COLUMN: "d1",
            INTERNAL_ROW_SOURCES_COLUMN: sheet_world.lineage((world.sheet_table, "r3")),
            "site_key": "A1",
            "name": "Tovin Hall",
            "stage": "Scoped",
            "notes": "fast",
        },
        {
            INTERNAL_ROW_ID_COLUMN: "d2",
            INTERNAL_ROW_SOURCES_COLUMN: sheet_world.lineage((world.sheet_table, "r4")),
            "site_key": "A2",
            "name": "Anders Hall",
            "stage": "Ready to close",
            "notes": "tall",
        },
    ]
    settings = settings_for(world) if settings_for is not None else {}
    mapping = sheet_world.mapping(world.session, world.project, derived, settings=settings)
    sheet_world.materialize(world, mapping)
    return mapping


def _declared(world: World) -> dict[str, Any]:
    return {
        "properties": {
            "stage": {
                "sources": [{"datatable_id": str(world.sheet_table.id), "column": "stage"}],
                "inverse_values": STAGES,
            }
        }
    }


def _edit_tovin(world: World, **properties: Any) -> None:
    apply_action_writeback(
        world.session,
        sheet_world.site(world, "Tovin"),
        properties=properties,
        authority="system",
        actor_id=None,
        operation_run_id=None,
    )
    world.session.commit()


def test_a_rewritten_value_is_written_in_its_declared_source_form(world: World) -> None:
    _derived(world, _declared)

    _edit_tovin(world, stage="Ready to close")

    assert world.sheet.cell(3, "stage") == "Ready to Close"
    assert world.sheet.cell(4, "stage") == "Ready to Close"
    assert [row.status for row in world.ledger()] == [STATUS_WRITTEN]
    assert world.ledger()[0].source_value == "Ready to Close"


def test_without_a_value_map_a_rewritten_value_is_refused_and_names_what_is_missing(
    world: World,
) -> None:
    # No table-level lineage and no declared source: the row lineage still
    # reaches the sheet row, whose "Work Scoped" is not the "Scoped"
    # Lodge read, so Lodge refuses rather than guess.
    _derived(world)

    with pytest.raises(SourceWritebackRefused, match="Declare how Lodge values map"):
        _edit_tovin(world, stage="Scheduled")

    world.session.rollback()
    assert world.sheet.batches == []
    assert sheet_world.site(world, "Tovin").properties["stage"] == "Scoped"


def test_a_value_the_declared_map_does_not_name_is_not_guessed(world: World) -> None:
    _derived(world, _declared)

    with pytest.raises(SourceWritebackRefused, match="'Closed'"):
        _edit_tovin(world, stage="Closed")

    world.session.rollback()
    assert world.sheet.batches == []


def test_suggestions_find_the_source_column_and_its_value_map(world: World) -> None:
    mapping = _derived(world)

    suggestions = suggest_sources(world.session, mapping, "stage")

    assert len(suggestions) == 1
    suggestion = suggestions[0]
    assert suggestion["datatable_id"] == str(world.sheet_table.id)
    assert suggestion["column"] == "stage"
    assert suggestion["inverse_values"] == {
        "Ready to close": "Ready to Close",
        "Scoped": "Work Scoped",
    }
