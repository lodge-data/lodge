"""The write-back review: per original source, the fields an app edits and whether edits reach it.

Checks configuration and lineage only; no provider is called and no row is read.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest

from backend.core.auth.base import AuthUser
from backend.models.access.users import User
from backend.models.assets.edges import AssetEdge
from backend.models.connectors.accounts import ConnectorAccount
from backend.models.knowledge.ontology_operations import OntologyOperationTypeDefinition
from backend.models.tables.source_writeback_review import WritebackReview, WritebackSource
from backend.modules.app_workspaces.writeback import _references, app_review
from backend.modules.ontology.source_writeback.review import build_review, review_lines
from backend.modules.ontology.source_writeback.targets import UNTRACED_REASON
from backend.tests.unit.source_writeback import sheet_world
from backend.tests.unit.source_writeback.sheet_world import World, sheet_world_fixture  # noqa: F401

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("native_scratch_for_small_tests")]

SHEETS_UPDATE = "google_drive.Row.update"


def _review(world: World, fields: dict[str, set[str]] | None = None) -> WritebackReview:
    return build_review(
        world.session,
        world.project.id,
        world.project.tenant_id,
        fields,
        scope="app" if fields is not None else "project",
        can_configure=True,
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


def _derived(world: World, columns: list[str]) -> Any:
    table = sheet_world.table(
        world.session, world.project, "Sites rollup", columns, connector=None, source_path="x"
    )
    world.session.add(
        AssetEdge(
            tenant_id=world.project.tenant_id,
            upstream_kind="datatable",
            upstream_id=world.sheet_table.id,
            downstream_kind="datatable",
            downstream_id=table.id,
            edge_type="derived_from",
        )
    )
    world.session.commit()
    return table


def _source(review: WritebackReview, kind: str) -> WritebackSource:
    return next(source for source in review.sources if source.kind == kind)


def test_a_read_only_sheet_login_blocks_each_field_with_one_permission_fix(world: World) -> None:
    sheet_world.mapping(world.session, world.project, world.sheet_table)
    login = _login(world, ["read"])

    review = _review(world, {"site": {"stage"}})

    source = _source(review, "google_drive")
    assert source.key == f"google_sheet:{sheet_world.FILE_ID}"
    assert source.url == f"https://docs.google.com/spreadsheets/d/{sheet_world.FILE_ID}/edit"
    [field] = source.fields
    assert (field.label, field.entity_label, field.status) == ("Stage", "Site", "blocked")
    assert field.queued
    [problem] = field.problems
    assert (problem.fix, problem.action, problem.account_id) == (
        "allow_edits",
        SHEETS_UPDATE,
        login.id,
    )
    assert problem.reason == "Lodge can read this sheet but not edit it."
    assert [(t.place, t.column) for t in field.targets] == [("Pipeline", "stage")]
    assert review_lines(review) == [
        "Acme shared sheets: edits to 1 field are saved in Lodge and wait for it (Stage). "
        "Lodge can read this sheet but not edit it."
    ]

    login.allowed_actions = ["read", SHEETS_UPDATE]
    world.session.add(login)
    world.session.commit()
    fixed = _review(world, {"site": {"stage"}})
    assert [f.status for f in _source(fixed, "google_drive").fields] == ["writes"]
    assert not fixed.blocked() and not review_lines(fixed)


def test_a_derived_field_gets_its_sheet_column_from_lineage(world: World) -> None:
    rollup = _derived(world, ["site_key", "name", "stage", "notes", "source_tabs"])
    mapping = sheet_world.mapping(world.session, world.project, rollup)
    config = dict(mapping.mapping_config)
    config["property_mappings"] = [
        *config["property_mappings"],
        {"property": "source_tabs", "column": "source_tabs"},
    ]
    mapping.mapping_config = config
    world.session.add(mapping)
    world.session.commit()

    review = _review(world, None)

    # Lineage records no column sources, so each field is matched to the
    # synced column of its own name: no setting to turn on.
    sheet = _source(review, "google_drive")
    fields = {f.property: f for f in sheet.fields}
    assert set(fields) == {"stage", "notes", "source_tabs"}
    assert [(t.datatable_id, t.column) for t in fields["stage"].targets] == [
        (world.sheet_table.id, "stage")
    ]
    assert fields["stage"].status == fields["notes"].status == "writes"
    # A column with no source of its name cannot be traced: edits are queued
    # until someone names its column, the one fix.
    untraced = fields["source_tabs"]
    assert (untraced.status, untraced.queued) == ("blocked", True)
    assert [(p.fix, p.reason) for p in untraced.problems] == [("pick_column", UNTRACED_REASON)]
    assert review_lines(review)[1:] == [
        f"{sheet.name}: edits to 1 field are saved in Lodge and wait for it (Source tabs). "
        f"{UNTRACED_REASON}"
    ]


def test_declared_columns_are_checked_where_they_are(world: World) -> None:
    rollup = _derived(world, ["site_key", "name", "stage", "notes"])
    settings = {
        "properties": {
            "stage": {"sources": [{"datatable_id": str(world.sheet_table.id), "column": "stage"}]}
        }
    }
    sheet_world.mapping(world.session, world.project, rollup, settings=settings)

    review = _review(world, {"site": {"stage"}})

    [field] = _source(review, "google_drive").fields
    assert field.status == "writes"
    assert [(t.datatable_id, t.column) for t in field.targets] == [(world.sheet_table.id, "stage")]


def test_a_table_without_synced_lineage_has_no_source_to_drift_from(world: World) -> None:
    upload = sheet_world.table(
        world.session,
        world.project,
        "Upload",
        ["site_key", "name", "stage", "notes"],
        connector=None,
        source_path="upload.csv",
    )
    sheet_world.mapping(world.session, world.project, upload)

    assert _review(world, None).sources == []


def test_fields_outside_the_app_and_an_app_that_edits_nothing_are_not_reviewed(
    world: World,
) -> None:
    sheet_world.mapping(world.session, world.project, world.sheet_table)

    assert _review(world, {"company": {"stage"}}).sources == []
    assert _review(world, {}).sources == []


def _operation(world: World, name: str) -> OntologyOperationTypeDefinition:
    return OntologyOperationTypeDefinition(
        id=uuid.uuid4(),
        project_id=world.project.id,
        tenant_id=world.project.tenant_id,
        name=name,
        display_name=name,
        target_entity_type="site",
    )


def test_an_operation_named_through_a_variable_is_found_by_its_literal(world: World) -> None:
    ops = [_operation(world, "move_prospect_stage"), _operation(world, "mark_signed")]
    source = (
        'const op = done ? "mark_signed" : "move_prospect_stage";\n'
        "await applyOperation(op, { targetEntityId });"
    )

    assert _references({"a.tsx": source}, ops) == {"mark_signed", "move_prospect_stage"}
    assert _references({"a.tsx": "applyOperation('mark_signed', x)"}, ops) == {"mark_signed"}
    assert _references({"a.tsx": "app.listEntities()"}, ops) == set()


@pytest.mark.parametrize(
    "source",
    [
        "const t = await listOperationTypes(); applyOperation(t[0].name, x);",
        "const t = await listOperationTypes(); applyOperationById(id, x); 'mark_signed';",
        "const t = await listOperationTypes(); run(t[0], x);",
        "const op = `mark_${kind}`; applyOperation(op, x);",
        'import { call } from "@lodge/sdk"; applyOperation(op, x);',
        "applyOperation(op, x);",
    ],
)
def test_an_operation_name_learned_at_run_time_falls_back_to_the_whole_project(
    world: World, source: str
) -> None:
    ops = [_operation(world, "mark_signed")]

    assert _references({"a.tsx": source}, ops) is None


def test_reading_definitions_does_not_hide_the_operations_an_app_names(world: World) -> None:
    ops = [_operation(world, "mark_signed"), _operation(world, "mark_lost")]
    read = "const types = await listOperationTypes();"
    queue = "await applyOperation(save.operation, { targetEntityId });"
    button = "save('mark_signed', athlete);"

    assert _references({"q.ts": read + queue, "a.tsx": button}, ops) == {"mark_signed"}
    assert _references({"a.tsx": read + "applyOperation('mark_lost', x);"}, ops) == {"mark_lost"}


def test_a_link_pattern_for_another_site_is_not_a_record_edit(world: World) -> None:
    ops = [_operation(world, "mark_signed")]
    edit = "await applyOperation('mark_signed', { targetEntityId });"
    link = r"const PERSON = /https:\/\/tasks\.example\.com\/0\/profile\/\d+/g;"
    profile = "await fetch(`/api/ontology/entities/${id}/profile`, { method: 'PATCH' });"

    assert _references({"a.tsx": edit, "links.ts": link}, ops) == {"mark_signed"}
    assert _references({"a.tsx": edit, "save.ts": profile}, ops) is None


def test_an_action_that_sends_to_another_app_is_listed_with_what_stops_it(
    world: World, admin_user: User
) -> None:
    login = _login(world, ["read", SHEETS_UPDATE])
    comment = _operation(world, "add_row")
    comment.execution_adapter = "connector_write"
    comment.adapter_config = {
        "connector_id": str(world.connector.id),
        "connector_type": "google_drive",
        "record_type": "Row",
        "operation": "create",
    }
    world.session.add_all([comment, _operation(world, "mark_signed")])
    world.session.commit()
    actor = AuthUser(
        user_id=str(admin_user.id),
        email=admin_user.email,
        display_name=admin_user.display_name,
        is_admin=True,
    )

    def sends(source: str) -> list[tuple[str, str, str | None]]:
        review = app_review(world.session, world.project.id, actor, {"a.tsx": source})
        assert review is not None
        return [(send.operation, send.action, send.problem) for send in review.sends]

    run = "applyOperation('add_row', x)"
    action = "google_drive.Row.create"
    assert sends(run) == [("add_row", action, "The connection does not allow this yet.")]
    assert sends("applyOperation('mark_signed', x)") == []

    login.allowed_actions = ["read", action]
    world.session.add(login)
    world.session.commit()
    assert sends(run) == [("add_row", action, None)]

    world.connector.status = "error"
    world.connector.last_error_kind = "auth_expired"
    world.session.add(world.connector)
    world.session.commit()
    assert sends(run) == [("add_row", action, "The connection needs reconnecting.")]
