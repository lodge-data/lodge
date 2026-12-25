"""Edits outside the profile and operation front doors reach the source too, or are refused.

A pipeline step that stores a value on a record, a reviewed fact that is
accepted, and the read that tells editors which fields are locked all go
through the same write-back: nothing a source syncs changes in Lodge only.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

import pytest

import backend.modules.managed_pipelines.property_writeback_runtime as runtime
from backend.core.agent.ontology_correction_temporal import (
    ObservationCorrection,
    write_observation_corrections,
)
from backend.models.assets.edges import AssetEdge
from backend.models.connectors.accounts import ConnectorAccount
from backend.models.connectors.configs import ConnectorConfig
from backend.modules.ontology.source_writeback.execute import SourceWritebackRefused
from backend.modules.ontology.source_writeback.readiness import EVENT_REASON
from backend.modules.ontology.source_writeback.verdict import entity_edit_locks, project_edit_locks
from backend.tests.unit.source_writeback import sheet_world
from backend.tests.unit.source_writeback.sheet_world import World, sheet_world_fixture  # noqa: F401

pytestmark = pytest.mark.usefixtures("native_scratch_for_small_tests")


def _seed(world: World) -> Any:
    values = ["A1", "Tovin Hall", "Logged", "fast"]
    world.sheet.put(3, values)
    world.rows[world.sheet_table.id] = [world.sheet_row(3, values)]
    mapping = sheet_world.mapping(world.session, world.project, world.sheet_table)
    sheet_world.materialize(world, mapping)
    return mapping


def _pipeline_write(world: World, notes: str) -> runtime.PropertyWritebackResult:
    return runtime.write_property_values(
        world.session,
        project=world.project,
        settings=runtime.PropertyWritebackSettings(
            entity_type="site",
            property_name="notes",
            value_field="notes",
            match_by="name",
            match_field="name",
        ),
        rows=[{"name": "Tovin Hall", "notes": notes}],
        producer=runtime.WritebackProducer(
            definition_id=uuid.uuid4(), run_id=uuid.uuid4(), node_key="score", actor_id=None
        ),
    )


def _observe_stage(world: World, value: str, actor_id: uuid.UUID) -> None:
    site = sheet_world.site(world)
    write_observation_corrections(
        world.session,
        [
            (
                site,
                ObservationCorrection(
                    entity_id=site.id,
                    property_name="stage",
                    observed_at=datetime(2026, 12, 15, tzinfo=UTC),
                    valid_from=datetime(2026, 12, 1, tzinfo=UTC),
                    valid_to=None,
                    value=value,
                    value_type="string",
                    source_locator=None,
                    idempotency_key=None,
                    evidence="The signed agreement is dated December 1.",
                ),
            )
        ],
        actor_id=actor_id,
    )


def _login(world: World, actions: list[str]) -> ConnectorAccount:
    login = ConnectorAccount(
        tenant_id=world.project.tenant_id,
        connector_type="google_drive",
        display_name="Google Drive",
        credentials_encrypted="unread",
        allowed_actions=actions,
        audience="tenant",
    )
    world.session.add(login)
    world.connector.account_id = login.id
    world.session.add(world.connector)
    world.session.commit()
    return login


def test_a_pipeline_value_is_written_to_the_sheet_cell_it_replaces(world: World) -> None:
    _seed(world)

    result = _pipeline_write(world, "injured")
    world.session.commit()

    assert (result.written, result.row_errors) == (1, 0)
    assert world.sheet.cell(3, "notes") == "injured"
    assert sheet_world.site(world).properties["notes"] == "injured"


def test_a_pipeline_value_its_source_cannot_take_is_a_row_error(world: World) -> None:
    world.connector.connector_type = "slack"
    world.session.add(world.connector)
    world.session.commit()
    _seed(world)

    result = _pipeline_write(world, "injured")
    world.session.commit()

    assert (result.written, result.row_errors) == (0, 1)
    assert "cannot edit one synced record" in result.rows[0][runtime.ERROR_COLUMN]
    assert sheet_world.site(world).properties["notes"] == "fast"
    assert world.sheet.batches == []


def test_a_corrected_latest_observation_is_written_to_the_sheet_cell(
    world: World, admin_user: Any
) -> None:
    _seed(world)

    _observe_stage(world, "Closed", admin_user.id)
    world.session.commit()

    assert world.sheet.cell(3, "stage") == "Closed"
    assert sheet_world.site(world).properties["stage"] == "Closed"


def test_a_corrected_observation_its_source_cannot_take_is_refused(
    world: World, admin_user: Any
) -> None:
    world.connector.connector_type = "slack"
    world.session.add(world.connector)
    world.session.commit()
    _seed(world)

    with pytest.raises(SourceWritebackRefused):
        _observe_stage(world, "Closed", admin_user.id)

    assert world.sheet.batches == []


def test_fields_the_sheet_login_may_not_edit_yet_stay_editable(world: World) -> None:
    # Edits wait for the permission instead of being refused (test_waiting_queue.py),
    # so a missing permission never locks a field.
    _seed(world)
    _login(world, ["read"])
    entity = sheet_world.site(world)

    locks = entity_edit_locks(
        world.session,
        entity_ids=[entity.id],
        tenant_id=entity.tenant_id,
        project_id=entity.project_id,
    )

    assert locks == {}
    assert project_edit_locks(world.session, world.project) == {}


def test_a_field_whose_source_can_never_take_the_edit_is_locked(world: World) -> None:
    world.connector.connector_type = "slack"
    world.session.add(world.connector)
    world.session.commit()
    _seed(world)
    entity = sheet_world.site(world)

    locks = entity_edit_locks(
        world.session,
        entity_ids=[entity.id],
        tenant_id=entity.tenant_id,
        project_id=entity.project_id,
    )

    assert set(locks) == {"stage", "notes"}
    assert all("something that happened" in reason for reason in locks.values())


def _rollup(world: World, sources: dict[str, list[tuple[Any, str]]]) -> Any:
    """A table a transform builds from synced tables, with its recorded column lineage."""
    rollup = sheet_world.table(
        world.session,
        world.project,
        "Sites rollup",
        list(sources),
        connector=None,
        source_path="x",
    )
    for upstream in {table.id for inputs in sources.values() for table, _ in inputs}:
        world.session.add(
            AssetEdge(
                tenant_id=world.project.tenant_id,
                upstream_kind="datatable",
                upstream_id=upstream,
                downstream_kind="datatable",
                downstream_id=rollup.id,
                edge_type="derived_from",
            )
        )
    rollup.columns = [
        {
            "name": name,
            "type": "TEXT",
            "source_columns": [{"table_id": str(table.id), "column": col} for table, col in inputs],
        }
        for name, inputs in sources.items()
    ]
    world.session.add(rollup)
    world.session.commit()
    sheet_world.mapping(world.session, world.project, rollup)
    return rollup


def _slack_table(world: World) -> Any:
    slack = ConnectorConfig(
        tenant_id=world.project.tenant_id,
        project_id=world.project.id,
        connector_type="slack",
        display_name="Slack",
        credentials_encrypted="",
    )
    world.session.add(slack)
    world.session.commit()
    return sheet_world.table(
        world.session,
        world.project,
        "Slack messages",
        ["stage", "notes"],
        connector=slack,
        source_path="slack:messages",
    )


def test_a_computed_column_locks_its_field_as_read_only(world: World) -> None:
    sheet = world.sheet_table
    _rollup(
        world,
        {
            "site_key": [(sheet, "site_key")],
            "name": [(sheet, "name")],
            "stage": [(sheet, "stage")],
            # The transform recorded that "notes" is computed (no source columns).
            "notes": [],
        },
    )

    locks = project_edit_locks(world.session, world.project)

    assert locks == {
        ("site", "notes"): "Lodge computes this from other fields. Edit those fields instead."
    }


def test_a_read_only_candidate_beside_a_writable_one_does_not_lock_the_field(
    world: World,
) -> None:
    sheet, slack = world.sheet_table, _slack_table(world)
    _rollup(
        world,
        {
            "site_key": [(sheet, "site_key")],
            "name": [(sheet, "name")],
            # Lineage names both; the edit goes to the cell that holds the value.
            "stage": [(sheet, "stage"), (slack, "stage")],
            # Only the messages: nothing Lodge can edit.
            "notes": [(slack, "notes")],
        },
    )

    locks = project_edit_locks(world.session, world.project)

    assert locks == {("site", "notes"): EVENT_REASON}
