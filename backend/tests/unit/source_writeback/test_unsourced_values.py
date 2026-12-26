"""An edit of a value the source leaves blank, with no cell to put it in, stays in Lodge.

A transform joins a roster sheet onto the pipeline: a prospect with no roster
row still reads a blank "notes" column from it. There is nothing in the roster
to disagree with, so the edit is kept through later runs, until the roster
gives the record a value of its own.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest

from backend.core.tables.ingestion.column_schema import (
    INTERNAL_ROW_ID_COLUMN,
    INTERNAL_ROW_SOURCES_COLUMN,
)
from backend.models.assets.edges import AssetEdge
from backend.modules.ontology.entity_profiles.ownership import apply_action_writeback
from backend.modules.ontology.source_writeback.cells import PropertySource, deciding_sources
from backend.modules.ontology.source_writeback.execute import SourceWritebackRefused
from backend.modules.ontology.source_writeback.holds import HOLD_KEY, set_hold
from backend.modules.ontology.source_writeback.settings import WritebackSettings
from backend.tests.unit.source_writeback import sheet_world
from backend.tests.unit.source_writeback.sheet_world import World, sheet_world_fixture  # noqa: F401

pytestmark = pytest.mark.usefixtures("native_scratch_for_small_tests")


def _joined(world: World, *, notes: str | None, computed: bool = False) -> tuple[Any, Any]:
    """The pipeline row of A1, joined to a roster that has no row for it."""
    values = ["A1", "Tovin Hall", "Logged", ""]
    world.sheet.put(3, values)
    world.rows[world.sheet_table.id] = [world.sheet_row(3, values)]
    roster = sheet_world.table(
        world.session,
        world.project,
        "Roster",
        ["site_key", "notes"],
        connector=world.connector,
        source_path=f"{sheet_world.FILE_ID}#sheet=Roster",
    )
    world.rows[roster.id] = []
    joined = sheet_world.table(
        world.session,
        world.project,
        "Sites",
        sheet_world.SHEET_COLUMNS,
        connector=None,
        source_path="transform://sites",
    )
    inputs = {name: (world.sheet_table, name) for name in ("site_key", "name", "stage")}
    joined.columns = [
        {
            "name": name,
            "type": "TEXT",
            "source_columns": [
                {"table_id": str(table.id), "column": column} for table, column in found
            ],
        }
        for name, found in {
            **{name: [pair] for name, pair in inputs.items()},
            "notes": [] if computed else [(roster, "notes")],
        }.items()
    ]
    world.session.add(joined)
    for upstream in (world.sheet_table, roster):
        world.session.add(
            AssetEdge(
                tenant_id=world.project.tenant_id,
                upstream_kind="datatable",
                upstream_id=upstream.id,
                downstream_kind="datatable",
                downstream_id=joined.id,
                edge_type="derived_from",
            )
        )
    world.session.commit()
    world.rows[joined.id] = [_row(world, notes)]
    mapping = sheet_world.mapping(world.session, world.project, joined)
    sheet_world.materialize(world, mapping)
    return mapping, joined


def _row(world: World, notes: str | None) -> dict[str, Any]:
    return {
        INTERNAL_ROW_ID_COLUMN: "d1",
        INTERNAL_ROW_SOURCES_COLUMN: sheet_world.lineage((world.sheet_table, "r3")),
        "site_key": "A1",
        "name": "Tovin Hall",
        "stage": "Logged",
        "notes": notes,
    }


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


@pytest.mark.parametrize("computed", [False, True])
def test_the_edit_is_kept_until_the_source_gives_a_value(world: World, computed: bool) -> None:
    mapping, joined = _joined(world, notes=None, computed=computed)

    _edit(world, notes="signed")

    assert world.sheet.batches == []
    assert world.ledger() == []
    sheet_world.materialize(world, mapping)
    assert sheet_world.site(world).properties["notes"] == "signed"

    _edit(world, notes="signed again")
    sheet_world.materialize(world, mapping)
    assert sheet_world.site(world).properties["notes"] == "signed again"

    world.rows[joined.id] = [_row(world, "from the roster")]
    sheet_world.materialize(world, mapping)
    properties = sheet_world.site(world).properties
    assert properties["notes"] == "from the roster"
    assert HOLD_KEY not in properties


@pytest.mark.parametrize("computed", [False, True])
def test_a_value_the_source_does_give_is_still_refused(world: World, computed: bool) -> None:
    _joined(world, notes="from the roster", computed=computed)

    with pytest.raises(SourceWritebackRefused):
        _edit(world, notes="mine")

    world.session.rollback()
    assert sheet_world.site(world).properties["notes"] == "from the roster"


def test_a_newer_source_value_ends_the_edit_for_every_mapping(world: World) -> None:
    mapping, joined = _joined(world, notes=None)
    _edit(world, notes="signed")
    entity = sheet_world.site(world)
    set_hold(
        entity,
        "notes",
        baseline=None,
        value="signed",
        written=False,
        mapping_id=uuid.uuid4(),
        value_type=None,
    )
    world.session.add(entity)
    world.session.commit()

    world.rows[joined.id] = [_row(world, "from the roster")]
    sheet_world.materialize(world, mapping)

    # A second mapping's leftover hold would put "signed" back on its next run.
    properties = sheet_world.site(world).properties
    assert properties["notes"] == "from the roster"
    assert HOLD_KEY not in properties


def test_a_source_that_holds_the_value_takes_the_edit_alone(world: World) -> None:
    mapping, _ = _joined(world, notes=None)
    blank = PropertySource(mapping, WritebackSettings(), "notes", None, unsourced=True)
    held = PropertySource(mapping, WritebackSettings(), "notes", "fast")

    assert deciding_sources([blank, held]) == [held]
    assert deciding_sources([blank]) == [blank]
