"""Google Sheets Row writes: append, keyed update with a row precondition, and move."""

import pytest

from backend.core.connectors.providers.google_drive.sheets_writeback import (
    SHEETS_SCOPE,
    GoogleSheetsWriter,
)
from backend.core.connectors.writers import ConnectorWriteError
from backend.tests.support.connector_writer_fakes import Reply, stub_connection

MODULE = "backend.core.connectors.providers.google_drive.sheets_writeback"
SHEET = "/v4/spreadsheets/roster-1"
BATCH = "/v4/spreadsheets/roster-1:batchUpdate"


def cell(value):
    entered = {"numberValue": value} if isinstance(value, (int, float)) else {"stringValue": value}
    return {"formattedValue": str(value), "userEnteredValue": entered}


def tab(sheet_id, title, rows):
    return {
        "properties": {"sheetId": sheet_id, "title": title},
        "data": [{"rowData": [{"values": [cell(value) for value in row]} for row in rows]}],
    }


ACTIVE = tab(
    0,
    "Active",
    [
        ["Athlete ID", "Name", "Status", "Sport"],
        ["A1", "Jo", "Active", "Soccer"],
        ["A2", "Sam", "Active", 7],
    ],
)
ROW_A2 = {"Athlete ID": "A2", "Name": "Sam", "Status": "Active"}


@pytest.fixture
def sheets(monkeypatch, writer_api):
    stub = stub_connection(
        monkeypatch, MODULE, {"refresh_token": "r", "granted_scopes": [SHEETS_SCOPE]}
    )
    monkeypatch.setattr(f"{MODULE}.access_token_from_credentials", lambda spec, secrets: "ya29")
    return stub


def write(write_context, operation, record):
    return GoogleSheetsWriter().write(
        write_context, record_type="Row", operation=operation, record=record, request_id="r"
    )


BASE = {"spreadsheet_id": "roster-1", "sheet": "Active"}


@pytest.mark.parametrize(
    ("operation", "record", "message"),
    [
        ("create", {"spreadsheet_id": "roster-1", "values": {"Name": "x"}}, "requires sheet"),
        ("create", {**BASE}, "values must map"),
        ("create", {**BASE, "values": {"Name": ["x"]}}, "text, a number"),
        (
            "update",
            {**BASE, "key_column": "Athlete ID", "key_value": "A2", "values": {"Status": "T"}},
            "expected must map",
        ),
        (
            "update",
            {
                **BASE,
                "key_column": "Athlete ID",
                "key_value": "A2",
                "values": {"Status": "T"},
                "expected": {"Name": "Sam"},
            },
            "key column",
        ),
        (
            "update",
            {
                **BASE,
                "key_column": "Athlete ID",
                "key_value": "A2",
                "values": {"Status": "T"},
                "expected": {"Athlete ID": "A2"},
            },
            "every column being changed: Status",
        ),
        (
            "update",
            {
                **BASE,
                "key_column": "Athlete ID",
                "key_value": "A2",
                "values": {"Status": "T"},
                "expected": {"Athlete ID": "A2", "Status": "Active"},
                "comparison": "unknown",
            },
            "comparison must be exact",
        ),
        (
            "move",
            {
                **BASE,
                "key_column": "Athlete ID",
                "key_value": "A2",
                "expected": ROW_A2,
                "target_sheet": "Active",
            },
            "different tab",
        ),
    ],
)
def test_invalid_rows_are_refused(operation, record, message):
    with pytest.raises(ConnectorWriteError, match=message):
        GoogleSheetsWriter().validate("Row", operation, record)


def test_changes_to_existing_rows_are_keyed_by_the_reviewed_row():
    writer = GoogleSheetsWriter()
    record = {
        **BASE,
        "key_column": "Athlete ID",
        "key_value": "A2",
        "expected": ROW_A2,
        "target_sheet": "Terminated",
    }

    def key(rec, request):
        return writer.receipt_key(
            record_type="Row", operation="move", record=rec, target_key="t", request_key=request
        )

    assert key(record, "r1") == key(record, "r2")
    assert key(record, "r1") != key({**record, "expected": {**ROW_A2, "Name": "Samuel"}}, "r1")
    assert key(record, "r1").startswith("roster-1:Active:A2:")
    assert (
        writer.receipt_key(
            record_type="Row", operation="create", record=BASE, target_key="t", request_key="r9"
        )
        == "r9"
    )


def test_append_places_values_under_their_headers(sheets, writer_api, write_context, write_events):
    writer_api.on(
        "GET", SHEET, Reply(body={"sheets": [tab(0, "Active", [["Athlete ID", "Name", "Status"]])]})
    )
    writer_api.on("POST", BATCH, Reply(body={"replies": [{}]}))

    result = write(
        write_context, "create", {**BASE, "values": {"Status": "Active", "Athlete ID": 31}}
    )

    assert result == {"spreadsheet_id": "roster-1", "sheet": "Active"}
    assert sheets.actions == ["google_drive.Row.create"]
    assert writer_api.requests[0].url.params.get_list("ranges") == ["'Active'!1:1"]
    assert writer_api.body(1) == {
        "requests": [
            {
                "appendCells": {
                    "sheetId": 0,
                    "rows": [
                        {
                            "values": [
                                {"userEnteredValue": {"numberValue": 31}},
                                {},
                                {"userEnteredValue": {"stringValue": "Active"}},
                            ]
                        }
                    ],
                    "fields": "userEnteredValue",
                }
            }
        ]
    }
    assert write_events == ["GET " + SHEET, "before_write", "POST " + BATCH]


def test_unknown_column_is_refused(sheets, writer_api, write_context):
    writer_api.on("GET", SHEET, Reply(body={"sheets": [tab(0, "Active", [["Name"]])]}))

    with pytest.raises(ConnectorWriteError, match="no 'Agent' column"):
        write(write_context, "create", {**BASE, "values": {"Agent": "x"}})

    assert writer_api.calls("POST", BATCH) == []


def test_update_refuses_a_row_changed_since_review(sheets, writer_api, write_context):
    writer_api.on("GET", SHEET, Reply(body={"sheets": [ACTIVE]}))
    reviewed = {**ROW_A2, "Name": "Samantha"}

    with pytest.raises(ConnectorWriteError, match="changed after it was reviewed") as caught:
        write(
            write_context,
            "update",
            {
                **BASE,
                "key_column": "Athlete ID",
                "key_value": "A2",
                "values": {"Name": "Sammy"},
                "expected": reviewed,
            },
        )

    assert caught.value.status_code == 409
    assert caught.value.response == {
        "changed": {"Name": {"expected": "Samantha", "current": "Sam"}}
    }
    assert writer_api.calls("POST", BATCH) == []


def test_update_sets_only_the_listed_cells(sheets, writer_api, write_context):
    writer_api.on("GET", SHEET, Reply(body={"sheets": [ACTIVE]}))
    writer_api.on("POST", BATCH, Reply(body={"replies": [{}]}))

    result = write(
        write_context,
        "update",
        {
            **BASE,
            "key_column": "Athlete ID",
            "key_value": "A2",
            "values": {"Status": "Inactive"},
            "expected": ROW_A2,
        },
    )

    assert result["row"] == 3
    assert writer_api.body(1)["requests"] == [
        {
            "updateCells": {
                "rows": [{"values": [{"userEnteredValue": {"stringValue": "Inactive"}}]}],
                "fields": "userEnteredValue",
                "start": {"sheetId": 0, "rowIndex": 2, "columnIndex": 2},
            }
        }
    ]


def test_update_matches_cells_typed_with_surrounding_spaces(sheets, writer_api, write_context):
    padded = tab(
        0,
        "Active",
        [
            ["Athlete ID", "Name", "Status", "Sport"],
            ["A2 ", "Sam ", "Active", 7],
        ],
    )
    writer_api.on("GET", SHEET, Reply(body={"sheets": [padded]}))
    writer_api.on("POST", BATCH, Reply(body={"replies": [{}]}))

    result = write(
        write_context,
        "update",
        {
            **BASE,
            "key_column": "Athlete ID",
            "key_value": "A2",
            "values": {"Name": "Sammy"},
            "expected": {"Athlete ID": "A2", "Name": "Sam"},
        },
    )

    assert result["row"] == 2
    assert writer_api.body(1)["requests"][0]["updateCells"]["rows"] == [
        {"values": [{"userEnteredValue": {"stringValue": "Sammy"}}]}
    ]


def test_exact_comparison_refuses_surrounding_whitespace_change(sheets, writer_api, write_context):
    padded = tab(0, "Active", [["Athlete ID", "Name"], ["A2", "Sam "]])
    writer_api.on("GET", SHEET, Reply(body={"sheets": [padded]}))
    record = {
        **BASE,
        "key_column": "Athlete ID",
        "key_value": "A2",
        "values": {"Name": "Sammy"},
        "expected": {"Athlete ID": "A2", "Name": "Sam"},
        "comparison": "exact",
    }
    GoogleSheetsWriter().validate("Row", "update", record)
    with pytest.raises(ConnectorWriteError, match="changed after it was reviewed"):
        write(write_context, "update", record)
    assert writer_api.calls("POST", BATCH) == []


def test_exact_comparison_accepts_the_refreshed_cell(sheets, writer_api, write_context):
    padded = tab(0, "Active", [["Athlete ID", "Name"], ["A2", "Sam "]])
    writer_api.on("GET", SHEET, Reply(body={"sheets": [padded]}))
    writer_api.on("POST", BATCH, Reply(body={"replies": [{}]}))
    record = {
        **BASE,
        "key_column": "Athlete ID",
        "key_value": "A2",
        "values": {"Name": "Sammy"},
        "expected": {"Athlete ID": "A2", "Name": "Sam "},
        "comparison": "exact",
    }
    GoogleSheetsWriter().validate("Row", "update", record)
    assert write(write_context, "update", record)["row"] == 2


def test_missing_or_duplicate_key_rows_are_refused(sheets, writer_api, write_context):
    doubled = tab(0, "Active", [["Athlete ID"], ["A2"], ["A2"]])
    writer_api.on("GET", SHEET, Reply(body={"sheets": [doubled]}), Reply(body={"sheets": [ACTIVE]}))
    record = {**BASE, "key_column": "Athlete ID", "values": {"Athlete ID": "A2"}}

    with pytest.raises(ConnectorWriteError, match="2 rows"):
        write(
            write_context, "update", {**record, "key_value": "A2", "expected": {"Athlete ID": "A2"}}
        )
    with pytest.raises(ConnectorWriteError, match="0 rows"):
        write(
            write_context,
            "update",
            {
                **record,
                "key_value": "A9",
                "values": {"Athlete ID": "A9"},
                "expected": {"Athlete ID": "A9"},
            },
        )


def test_move_appends_to_the_target_tab_and_deletes_in_one_batch(
    sheets, writer_api, write_context, write_events
):
    terminated = tab(4, "Terminated", [["Name", "Athlete ID", "Status", "Sport", "Reason"]])
    writer_api.on("GET", SHEET, Reply(body={"sheets": [ACTIVE, terminated]}))
    writer_api.on("POST", BATCH, Reply(body={"replies": [{}, {}]}))

    result = write(
        write_context,
        "move",
        {
            **BASE,
            "target_sheet": "Terminated",
            "key_column": "Athlete ID",
            "key_value": "A2",
            "expected": ROW_A2,
            "values": {"Status": "Terminated"},
        },
    )

    assert result == {"spreadsheet_id": "roster-1", "sheet": "Terminated", "moved_from_row": 3}
    assert writer_api.requests[0].url.params.get_list("ranges") == ["'Active'", "'Terminated'!1:1"]
    append, delete = writer_api.body(1)["requests"]
    assert append["appendCells"]["sheetId"] == 4
    assert append["appendCells"]["fields"] == "userEnteredValue,userEnteredFormat"
    assert append["appendCells"]["rows"][0]["values"] == [
        {"userEnteredValue": {"stringValue": "Sam"}},
        {"userEnteredValue": {"stringValue": "A2"}},
        {"userEnteredValue": {"stringValue": "Terminated"}},
        {"userEnteredValue": {"numberValue": 7}},
    ]
    assert delete == {
        "deleteDimension": {
            "range": {"sheetId": 0, "dimension": "ROWS", "startIndex": 2, "endIndex": 3}
        }
    }
    assert write_events.count("before_write") == 1


def test_move_never_drops_a_column_the_target_lacks(sheets, writer_api, write_context):
    narrow = tab(4, "Terminated", [["Athlete ID", "Name", "Status"]])
    writer_api.on("GET", SHEET, Reply(body={"sheets": [ACTIVE, narrow]}))

    with pytest.raises(ConnectorWriteError, match="no 'Sport' column"):
        write(
            write_context,
            "move",
            {
                **BASE,
                "target_sheet": "Terminated",
                "key_column": "Athlete ID",
                "key_value": "A2",
                "expected": ROW_A2,
            },
        )

    assert writer_api.calls("POST", BATCH) == []


def test_old_connections_are_told_to_reconnect_for_sheets(sheets, writer_api, write_context):
    denied = {
        "error": {
            "code": 403,
            "status": "PERMISSION_DENIED",
            "message": "Request had insufficient authentication scopes.",
            "details": [{"reason": "ACCESS_TOKEN_SCOPE_INSUFFICIENT"}],
        }
    }
    writer_api.on("GET", SHEET, Reply(status=403, body=denied))

    with pytest.raises(ConnectorWriteError, match="Reconnect it to allow Sheets edits") as caught:
        write(write_context, "create", {**BASE, "values": {"Name": "x"}})

    assert caught.value.provider_details == {"google_status": "PERMISSION_DENIED"}
    assert caught.value.response == denied


def test_missing_tab_is_refused(sheets, writer_api, write_context):
    writer_api.on("GET", SHEET, Reply(body={"sheets": [ACTIVE]}))

    with pytest.raises(ConnectorWriteError, match="no tab named 'Terminated'"):
        write(
            write_context,
            "move",
            {
                **BASE,
                "target_sheet": "Terminated",
                "key_column": "Athlete ID",
                "key_value": "A2",
                "expected": ROW_A2,
            },
        )


def test_a_connection_signed_in_before_sheets_access_is_sent_to_sign_in(
    monkeypatch, writer_api, write_context
):
    stub_connection(monkeypatch, MODULE, {"refresh_token": "r"})

    with pytest.raises(ConnectorWriteError, match="Sign in to Google again") as caught:
        write(write_context, "create", {**BASE, "values": {"Name": "x"}})

    assert caught.value.status_code == 409
    assert writer_api.requests == []


def test_sheets_writes_require_the_spreadsheets_scope_before_the_step_runs(
    db_session, project, admin_user
):
    from backend.core.connectors.security.crypto import encrypt_credentials
    from backend.core.connectors.security.requirements import (
        ConnectionRequired,
        require_step_connection,
    )
    from backend.core.connectors.writers.connection import write_requirement
    from backend.models.connectors.configs import ConnectorConfig

    def connection(secrets):
        connector = ConnectorConfig(
            project_id=project.id,
            tenant_id=project.tenant_id,
            connector_type="google_drive",
            display_name="Roster drive",
            credentials_encrypted=encrypt_credentials(secrets),
            status="active",
        )
        db_session.add(connector)
        db_session.commit()
        return connector

    requirement = write_requirement("google_drive", "Row", "move", background=False)
    assert requirement.scopes == [SHEETS_SCOPE]
    old = connection({"refresh_token": "r"})
    with pytest.raises(ConnectionRequired) as caught:
        require_step_connection(
            db_session,
            requirement=requirement,
            project_id=project.id,
            tenant_id=project.tenant_id,
            actor_id=admin_user.id,
            connector_id=old.id,
        )
    assert caught.value.detail["code"] == "connection_required"
    assert "Sign in to Google again" in caught.value.detail["connection"]["reason"]
    fresh = connection({"refresh_token": "r", "granted_scopes": [SHEETS_SCOPE]})
    assert (
        require_step_connection(
            db_session,
            requirement=requirement,
            project_id=project.id,
            tenant_id=project.tenant_id,
            actor_id=admin_user.id,
            connector_id=fresh.id,
        ).id
        == fresh.id
    )
