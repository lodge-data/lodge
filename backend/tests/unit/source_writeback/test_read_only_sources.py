"""Read-only sources never ask to pick columns, reconnect, configure, or queue edits.

Covers every analogous way a synced source cannot take edits:
- connectors with no row addresser (ESPN, FRED, Postgres, Slack, Gmail)
- read-only record types on writable connectors (Drive non-sheets, HubSpot tickets,
  Salesloft calls, Asana projects, Quo calls, NetSuite non-PO, Paperless non-quotes,
  Epicor non-BAQ, ERPNext non-doctype)
- writable tables whose synced columns are all read-only (e.g. NetSuite PO without memo,
  HubSpot contacts with only system fields, Epicor BAQ primary keys / reserved fields)
- disconnected/errored read-only sources and missing columns on read-only sources
- mixed upstreams (read-only + writable) grouping untraced fields under the writable source
- row-lineage-only derived tables, suggestions, and settings validation
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from typing import Any

import pytest

from backend.core.tables.ingestion.column_schema import (
    INTERNAL_ROW_ID_COLUMN,
    INTERNAL_ROW_SOURCES_COLUMN,
)
from backend.models.assets.edges import AssetEdge
from backend.models.connectors.accounts import ConnectorAccount
from backend.models.connectors.configs import ConnectorConfig
from backend.models.tables.source_writebacks import STATUS_QUEUED
from backend.modules.ontology.source_writeback.address_erp import PAPERLESS_QUOTES_PATH
from backend.modules.ontology.source_writeback.configure import set_source_writeback
from backend.modules.ontology.source_writeback.execute import SourceWritebackRefused
from backend.modules.ontology.source_writeback.readiness import (
    EVENT_REASON,
    Problem,
    ReadOnly,
    check_target,
    table_read_only,
    target_read_only,
    upstream_read_only,
)
from backend.modules.ontology.source_writeback.review import build_review, review_lines
from backend.modules.ontology.source_writeback.scope import note_source_edit
from backend.modules.ontology.source_writeback.settings import SourceWritebackSettingsError
from backend.modules.ontology.source_writeback.suggest import suggest_sources
from backend.modules.ontology.source_writeback.targets import UNTRACED_REASON
from backend.modules.ontology.source_writeback.verdict import project_edit_locks
from backend.tests.unit.source_writeback import sheet_world
from backend.tests.unit.source_writeback.sheet_world import World, sheet_world_fixture  # noqa: F401

pytestmark = pytest.mark.usefixtures("native_scratch_for_small_tests")

BAQ_URL = "https://erp.example.com/server/api/v2/odata/EPIC06/BaqSvc/OpenJobs/Data"
NETSUITE_PO_URL = "https://123456.suitetalk.api.netsuite.com/services/rest/record/v1/purchaseOrder"


def _row(
    connector_type: str,
    *,
    source_path: str = "",
    columns: list[str] | None = None,
    status: str = "active",
    last_error_kind: str | None = None,
    primary_keys: list[str] | None = None,
    account_id: uuid.UUID | None = None,
    account_status: str | None = None,
    allowed_actions: list[str] | None = None,
) -> Any:
    return SimpleNamespace(
        id=uuid.uuid4(),
        display_name="Source table",
        connector_type=connector_type,
        source_path=source_path,
        columns=[{"name": name, "type": "TEXT"} for name in (columns or [])],
        status=status,
        last_error_kind=last_error_kind,
        primary_keys=primary_keys,
        account_id=account_id,
        account_status=account_status,
        allowed_actions=allowed_actions,
    )


def _connector_table(
    world: World,
    *,
    connector_type: str,
    display_name: str,
    source_path: str,
    columns: list[str],
    status: str = "active",
    config_json: dict[str, Any] | None = None,
) -> Any:
    connector = ConnectorConfig(
        tenant_id=world.project.tenant_id,
        project_id=world.project.id,
        connector_type=connector_type,
        display_name=display_name,
        credentials_encrypted="",
        status=status,
        config_json=config_json or {},
    )
    world.session.add(connector)
    world.session.commit()
    return sheet_world.table(
        world.session,
        world.project,
        display_name,
        columns,
        connector=connector,
        source_path=source_path,
    )


def _derived(world: World, upstreams: list[Any], columns: list[str], name: str = "Derived") -> Any:
    table = sheet_world.table(
        world.session,
        world.project,
        name,
        columns,
        connector=None,
        source_path="transform://derived",
    )
    for upstream in upstreams:
        world.session.add(
            AssetEdge(
                tenant_id=world.project.tenant_id,
                upstream_kind="datatable",
                upstream_id=upstream.id,
                downstream_kind="datatable",
                downstream_id=table.id,
                edge_type="derived_from",
            )
        )
    world.session.commit()
    return table


# 1. Pure readiness checks across all analogous read-only cases


@pytest.mark.parametrize(
    ("connector_type", "source_path", "columns", "expected_reason"),
    [
        ("espn", "espn:plays:basketball", ["play_id", "text"], "never edits"),
        ("fred", "fred:series", ["date", "value"], "never edits"),
        ("postgres", "public.orders", ["id", "total"], "never edits"),
        ("slack", "slack:messages", ["ts", "text"], EVENT_REASON),
        ("gmail", "gmail:messages", ["id", "subject"], EVENT_REASON),
        ("quo", "quo:calls", ["id", "summary"], EVENT_REASON),
        ("google_drive", "drive_pdf_1234567890", ["page", "text"], "never edits"),
        ("hubspot", "hubspot:tickets", ["id", "subject"], "never edits"),
        ("salesloft", "salesloft:calls", ["id", "notes"], "never edits"),
        ("asana", "https://app.asana.com/api/1.0/projects", ["gid", "name"], "never edits"),
        ("google_calendar", "google_calendar:calendars", ["id", "summary"], "never edits"),
        ("google_directory", "google_directory:groups", ["id", "name"], "never edits"),
        ("epicor", "https://erp.example.com/other", ["id", "value"], "never edits"),
        ("erpnext", "https://erp.example.com/not-a-doctype", ["name", "status"], "never edits"),
        (
            "netsuite",
            "https://123456.suitetalk.api.netsuite.com/other",
            ["id", "memo"],
            "never edits",
        ),
        (
            "paperless_parts",
            "https://api.paperlessparts.com/v1/orders",
            ["id", "status"],
            "never edits",
        ),
        # Writable record type, but every synced column is inherently read-only.
        ("netsuite", NETSUITE_PO_URL, ["id", "total"], "never edits"),
        ("paperless_parts", PAPERLESS_QUOTES_PATH, ["number", "total"], "never edits"),
        (
            "hubspot",
            "hubspot:contacts",
            ["id", "createdat", "updatedat", "lodge_source_json"],
            "never edits",
        ),
    ],
)
def test_read_only_sources_stay_read_only_even_when_disconnected_or_column_missing(
    connector_type: str,
    source_path: str,
    columns: list[str],
    expected_reason: str,
) -> None:
    broken_row = _row(
        connector_type,
        source_path=source_path,
        columns=columns,
        status="error",
        last_error_kind="auth_expired",
    )

    assert isinstance(table_read_only(broken_row), ReadOnly)
    assert expected_reason in table_read_only(broken_row).reason  # type: ignore[union-attr]

    # Disconnected connection and missing column still resolve to ReadOnly, never reconnect/pick.
    for col_name in (columns[0], "renamed_missing_column"):
        result = check_target(broken_row, col_name, "refuse")
        assert isinstance(result, ReadOnly)
        assert expected_reason in result.reason


def test_sanitized_and_key_read_only_columns_never_ask_for_reconnect() -> None:
    hubspot = _row(
        "hubspot",
        source_path="hubspot:contacts",
        columns=["id", "createdat", "updatedat", "lodge_source_json", "firstname"],
        status="error",
        last_error_kind="auth_expired",
    )
    assert table_read_only(hubspot) is None
    for col_name in ("id", "createdat", "updatedat", "lodge_source_json"):
        assert isinstance(check_target(hubspot, col_name, "refuse"), ReadOnly)
        assert isinstance(target_read_only(hubspot, col_name), ReadOnly)
    # A writable column on the same disconnected table still asks to reconnect.
    writable_check = check_target(hubspot, "firstname", "refuse")
    assert isinstance(writable_check, Problem) and writable_check.fix == "reconnect"

    epicor = _row(
        "epicor",
        source_path=BAQ_URL,
        columns=["JobNum", "SysRowID", "Qty"],
        primary_keys=["JobNum"],
        status="error",
    )
    assert isinstance(check_target(epicor, "JobNum", "lodge_wins"), ReadOnly)
    assert isinstance(check_target(epicor, "SysRowID", "lodge_wins"), ReadOnly)
    epicor_no_keys = _row(
        "epicor",
        source_path=BAQ_URL,
        columns=["JobNum", "Qty"],
        primary_keys=None,
    )
    no_keys_check = check_target(epicor_no_keys, "Qty", "lodge_wins")
    assert isinstance(no_keys_check, Problem) and no_keys_check.fix == "reconnect"


def test_upstream_read_only_requires_every_upstream_to_be_read_only() -> None:
    espn = _row("espn", source_path="espn:plays:basketball", columns=["play_id"])
    slack = _row("slack", source_path="slack:messages", columns=["ts"])
    sheet = _row(
        "google_drive",
        source_path=f"{sheet_world.FILE_ID}#sheet=Pipeline",
        columns=["stage"],
    )

    assert isinstance(upstream_read_only([espn]), ReadOnly)
    combined = upstream_read_only([espn, slack])
    assert isinstance(combined, ReadOnly) and combined.reason == EVENT_REASON
    assert upstream_read_only([espn, sheet]) is None
    assert upstream_read_only([]) is None


# 2. End-to-end review, locks, runtime edit refusal (never queued), mixed upstreams


def test_untraced_fields_from_espn_are_read_only_never_pick_column_or_queued(world: World) -> None:
    espn = _connector_table(
        world,
        connector_type="espn",
        display_name="ESPN play-by-play",
        source_path="espn:plays:basketball",
        columns=["game_id", "clock", "play_text"],
    )
    derived = _derived(
        world,
        [espn],
        ["site_key", "name", "stage", "notes", "attack_direction", "crossing_video_s"],
        name="Possessions",
    )
    world.rows[espn.id] = [
        {INTERNAL_ROW_ID_COLUMN: "e1", "game_id": "401", "clock": "10:00", "play_text": "Pass"}
    ]
    world.rows[derived.id] = [
        {
            INTERNAL_ROW_ID_COLUMN: "d1",
            INTERNAL_ROW_SOURCES_COLUMN: sheet_world.lineage((espn, "e1")),
            "site_key": "P1",
            "name": "Possession 1",
            "stage": "fast",
            "notes": "right",
            "attack_direction": "right",
            "crossing_video_s": "12.4",
        }
    ]
    mapping = sheet_world.mapping(world.session, world.project, derived)
    config = dict(mapping.mapping_config)
    config["property_mappings"] = [
        *config["property_mappings"],
        {"property": "attack_direction", "column": "attack_direction"},
        {"property": "crossing_video_s", "column": "crossing_video_s"},
    ]
    mapping.mapping_config = config
    world.session.add(mapping)
    world.session.commit()
    sheet_world.materialize(world, mapping)

    review = build_review(
        world.session,
        world.project.id,
        world.project.tenant_id,
        None,
        scope="project",
        can_configure=True,
    )
    assert not review.blocked()
    assert review_lines(review) == []
    assert [s.kind for s in review.sources] == ["espn"]
    [espn_source] = review.sources
    assert len(espn_source.fields) == 4
    assert all(
        f.status == "read_only" and not f.problems and not f.queued for f in espn_source.fields
    )

    locks = project_edit_locks(world.session, world.project)
    assert set(locks) == {
        ("site", "stage"),
        ("site", "notes"),
        ("site", "attack_direction"),
        ("site", "crossing_video_s"),
    }
    assert all("never edits" in reason for reason in locks.values())

    # Attempting to edit an untraced ESPN-derived field refuses immediately; never queues.
    entity = sheet_world.site(world, "Possession 1")
    with pytest.raises(SourceWritebackRefused, match="never edits"):
        note_source_edit(
            world.session,
            entity,
            {"attack_direction": "left"},
            temporal={},
            actor_id=None,
            operation_run_id=None,
        )
    world.session.rollback()
    assert [r for r in world.ledger() if r.status == STATUS_QUEUED] == []


def test_mixed_readonly_and_writable_upstream_groups_untraced_field_under_writable_source(
    world: World,
) -> None:
    espn = _connector_table(
        world,
        connector_type="espn",
        display_name="ESPN play-by-play",
        source_path="espn:plays:basketball",
        columns=["game_id", "play_text"],
    )
    derived = _derived(
        world,
        [espn, world.sheet_table],
        ["site_key", "name", "stage", "notes", "custom_tag"],
        name="Joined study",
    )
    mapping = sheet_world.mapping(world.session, world.project, derived)
    config = dict(mapping.mapping_config)
    config["property_mappings"] = [
        *config["property_mappings"],
        {"property": "custom_tag", "column": "custom_tag"},
    ]
    mapping.mapping_config = config
    world.session.add(mapping)
    world.session.commit()

    review = build_review(
        world.session,
        world.project.id,
        world.project.tenant_id,
        None,
        scope="project",
        can_configure=True,
    )
    by_kind = {source.kind: source for source in review.sources}
    # ESPN has no blocked fields and never gets the pick_column step.
    assert "espn" not in by_kind
    sheet = by_kind["google_drive"]
    custom_tag = next(f for f in sheet.fields if f.property == "custom_tag")
    assert (custom_tag.status, custom_tag.queued) == ("blocked", True)
    assert [(p.fix, p.reason) for p in custom_tag.problems] == [("pick_column", UNTRACED_REASON)]


def test_row_lineage_only_from_readonly_source_refuses_instead_of_queuing(world: World) -> None:
    espn = _connector_table(
        world,
        connector_type="espn",
        display_name="ESPN play-by-play",
        source_path="espn:plays:basketball",
        columns=["game_id", "raw_side"],
    )
    # No AssetEdge derived_from recorded: only __lodge_row_sources exists.
    derived = sheet_world.table(
        world.session,
        world.project,
        "Row-lineage only",
        ["site_key", "name", "stage", "notes"],
        connector=None,
        source_path="transform://no-edge",
    )
    world.rows[espn.id] = [{INTERNAL_ROW_ID_COLUMN: "e1", "game_id": "401", "raw_side": "HOME"}]
    world.rows[derived.id] = [
        {
            INTERNAL_ROW_ID_COLUMN: "d1",
            INTERNAL_ROW_SOURCES_COLUMN: sheet_world.lineage((espn, "e1")),
            "site_key": "P1",
            "name": "Possession 1",
            "stage": "Home",
            "notes": "computed",
        }
    ]
    mapping = sheet_world.mapping(world.session, world.project, derived)
    sheet_world.materialize(world, mapping)

    entity = sheet_world.site(world, "Possession 1")
    with pytest.raises(SourceWritebackRefused, match="never edits"):
        note_source_edit(
            world.session,
            entity,
            {"stage": "Away"},
            temporal={},
            actor_id=None,
            operation_run_id=None,
        )
    world.session.rollback()
    assert [r for r in world.ledger() if r.status == STATUS_QUEUED] == []


def test_rewritten_value_from_readonly_source_refuses_without_asking_for_value_map(
    world: World,
) -> None:
    espn = _connector_table(
        world,
        connector_type="espn",
        display_name="ESPN play-by-play",
        source_path="espn:plays:basketball",
        columns=["game_id", "stage"],
    )
    derived = _derived(world, [espn], ["site_key", "name", "stage", "notes"])
    world.rows[espn.id] = [{INTERNAL_ROW_ID_COLUMN: "e1", "game_id": "401", "stage": "Q1_RAW"}]
    world.rows[derived.id] = [
        {
            INTERNAL_ROW_ID_COLUMN: "d1",
            INTERNAL_ROW_SOURCES_COLUMN: sheet_world.lineage((espn, "e1")),
            "site_key": "P1",
            "name": "Possession 1",
            "stage": "Q1",
            "notes": "fast",
        }
    ]
    mapping = sheet_world.mapping(world.session, world.project, derived)
    sheet_world.materialize(world, mapping)

    entity = sheet_world.site(world, "Possession 1")
    with pytest.raises(SourceWritebackRefused, match="never edits") as exc_info:
        note_source_edit(
            world.session,
            entity,
            {"stage": "Q2"},
            temporal={},
            actor_id=None,
            operation_run_id=None,
        )
    assert "Declare how Lodge values map" not in str(exc_info.value)


# 3. Suggestions and settings validation reject read-only targets


def test_suggestions_skip_readonly_sources_and_readonly_columns(world: World) -> None:
    espn = _connector_table(
        world,
        connector_type="espn",
        display_name="ESPN play-by-play",
        source_path="espn:plays:basketball",
        columns=["site_key", "name", "stage", "notes"],
    )
    direct_espn_mapping = sheet_world.mapping(world.session, world.project, espn)
    assert suggest_sources(world.session, direct_espn_mapping, "stage") == []

    # Derived from both ESPN and Google Sheet: suggest only the sheet, never ESPN.
    values_a = ["A1", "Tovin Hall", "Work Scoped", "fast"]
    values_b = ["A2", "Anders Hall", "Ready to Close", "tall"]
    world.rows[world.sheet_table.id] = [
        world.sheet_row(3, values_a),
        world.sheet_row(4, values_b),
    ]
    world.rows[espn.id] = [
        {
            INTERNAL_ROW_ID_COLUMN: "e1",
            "site_key": "A1",
            "name": "Tovin Hall",
            "stage": "Work Scoped",
            "notes": "fast",
        },
        {
            INTERNAL_ROW_ID_COLUMN: "e2",
            "site_key": "A2",
            "name": "Anders Hall",
            "stage": "Ready to Close",
            "notes": "tall",
        },
    ]
    derived = _derived(world, [espn, world.sheet_table], ["site_key", "name", "stage", "notes"])
    world.rows[derived.id] = [
        {
            INTERNAL_ROW_ID_COLUMN: "d1",
            INTERNAL_ROW_SOURCES_COLUMN: sheet_world.lineage(
                (espn, "e1"), (world.sheet_table, "r3")
            ),
            "site_key": "A1",
            "name": "Tovin Hall",
            "stage": "Scoped",
            "notes": "fast",
        },
        {
            INTERNAL_ROW_ID_COLUMN: "d2",
            INTERNAL_ROW_SOURCES_COLUMN: sheet_world.lineage(
                (espn, "e2"), (world.sheet_table, "r4")
            ),
            "site_key": "A2",
            "name": "Anders Hall",
            "stage": "Ready to close",
            "notes": "tall",
        },
    ]
    derived_mapping = sheet_world.mapping(world.session, world.project, derived)

    suggestions = suggest_sources(world.session, derived_mapping, "stage")
    assert [(s["datatable_id"], s["column"]) for s in suggestions] == [
        (str(world.sheet_table.id), "stage")
    ]


def test_configure_refuses_readonly_source_or_column_but_allows_sheet_awaiting_permission(
    world: World,
) -> None:
    espn = _connector_table(
        world,
        connector_type="espn",
        display_name="ESPN play-by-play",
        source_path="espn:plays:basketball",
        columns=["game_id", "stage"],
    )
    hubspot = _connector_table(
        world,
        connector_type="hubspot",
        display_name="HubSpot contacts",
        source_path="hubspot:contacts",
        columns=["id", "updatedat", "firstname"],
    )
    derived = _derived(
        world, [espn, hubspot, world.sheet_table], ["site_key", "name", "stage", "notes"]
    )
    mapping = sheet_world.mapping(world.session, world.project, derived)

    with pytest.raises(SourceWritebackSettingsError, match="never edits"):
        set_source_writeback(
            world.session,
            mapping=mapping,
            raw={
                "properties": {
                    "stage": {"sources": [{"datatable_id": str(espn.id), "column": "stage"}]}
                }
            },
            actor_id=None,
        )

    with pytest.raises(SourceWritebackSettingsError, match="read-only in the source"):
        set_source_writeback(
            world.session,
            mapping=mapping,
            raw={
                "properties": {
                    "stage": {"sources": [{"datatable_id": str(hubspot.id), "column": "updatedat"}]}
                }
            },
            actor_id=None,
        )

    # A Google Sheet whose login currently lacks edit permission is still configurable.
    login = ConnectorAccount(
        tenant_id=world.project.tenant_id,
        connector_type="google_drive",
        display_name="Google Drive",
        credentials_encrypted="unread",
        allowed_actions=["read"],
        audience="tenant",
    )
    world.session.add(login)
    world.connector.account_id = login.id
    world.session.add(world.connector)
    world.session.commit()

    updated = set_source_writeback(
        world.session,
        mapping=mapping,
        raw={
            "properties": {
                "stage": {
                    "sources": [{"datatable_id": str(world.sheet_table.id), "column": "stage"}]
                }
            }
        },
        actor_id=None,
    )
    assert updated.source_writeback["properties"]["stage"]["sources"] == [
        {"datatable_id": str(world.sheet_table.id), "column": "stage"}
    ]
