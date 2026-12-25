"""Raw internal error text never reaches a person through a JSON answer or stream."""

from __future__ import annotations

import json

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.testclient import TestClient

from backend.core import public_errors
from backend.core.io.sse import format_sse
from backend.core.middleware.public_errors import PublicErrorMiddleware
from backend.core.public_errors import public_error_text, scrub_error_fields, scrub_json_body

PRIVILEGE_ERROR = """(psycopg2.errors.InsufficientPrivilege) Changing protected access inputs \
requires current authority or an approved source
CONTEXT:  PL/pgSQL function lodge_private.guard_grant_input_statement() line 142 at RAISE
[SQL: INSERT INTO entity_relationships (tenant_id, write_scope) VALUES (%(tenant_id__0)s)]
[parameters: {'to_entity_id__0': UUID('aaaaaaaa-0000-4000-8000-000000000001'), \
'write_scope__0': 'tabular_relationship_join:a0000001 timeout'}]
(Background on this error at: https://sqlalche.me/e/20/f405)"""

DRIVE_RATE_LIMIT = (
    "<HttpError 403 when requesting https://www.googleapis.com/drive/v3/files?q=x"
    '&includeItemsFromAllDrives=true&alt=json returned "User rate limit exceeded.". '
    "Details: \"[{'message': 'User rate limit exceeded.', 'domain': 'usageLimits', "
    "'reason': 'userRateLimitExceeded'}]\">"
)

TRACEBACK = """Traceback (most recent call last):
  File "/app/backend/workers/x.py", line 3, in run
sqlalchemy.exc.OperationalError: (psycopg2.OperationalError) connection to server failed: \
Connection refused"""

# Fragments that must never appear in anything shown to a person.
RAW_FRAGMENTS = (
    "psycopg2.",
    "sqlalchemy.",
    "Traceback",
    "[SQL:",
    "[parameters:",
    "CONTEXT:",
    "HttpError",
    "/app/backend/",
    "UUID(",
    " at 0x",
)

RAW_SAMPLES = (
    PRIVILEGE_ERROR,
    DRIVE_RATE_LIMIT,
    TRACEBACK,
    "(psycopg2.errors.LockNotAvailable) canceling statement due to lock timeout\n[SQL: UPDATE t]",
    "(psycopg2.errors.QueryCanceled) canceling statement due to statement timeout\n[SQL: SELECT]",
    '<HttpError 500 when requesting https://x returned "Backend Error". Details: "[{\'r\': 1}]">',
    '(psycopg2.errors.UndefinedObject) role "x" does not exist\n[SQL: SET ROLE x]',
    "Could not refresh instance '<DataTable at 0x7c234b93b250>'",
    "Instance <backend.models.tables.DataTable object at 0x7f00aa11> is not bound to a Session",
)


def _assert_public(text: str) -> None:
    for fragment in RAW_FRAGMENTS:
        assert fragment not in text, f"{fragment!r} leaked into {text!r}"


@pytest.mark.parametrize("raw", RAW_SAMPLES)
def test_raw_errors_become_plain_messages(raw: str) -> None:
    text = public_error_text(raw)
    _assert_public(text)
    assert text.strip()


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (PRIVILEGE_ERROR, public_errors.NOT_ALLOWED),
        (DRIVE_RATE_LIMIT, public_errors.RATE_LIMITED),
        (TRACEBACK, public_errors.UNREACHABLE),
        (RAW_SAMPLES[3], public_errors.BUSY),
        (RAW_SAMPLES[4], public_errors.TOO_SLOW),
        (RAW_SAMPLES[5], public_errors.PROVIDER_FAILED),
        (RAW_SAMPLES[6], public_errors.INTERNAL),
        (
            "TimeoutError: QueuePool limit of size 1 overflow 0 reached, connection timed out, "
            "timeout 10.00 (Background on this error at: https://sqlalche.me/e/20/3o7r)",
            public_errors.NO_CONNECTION,
        ),
    ],
)
def test_each_kind_of_failure_gets_its_own_advice(raw: str, expected: str) -> None:
    assert public_error_text(raw) == expected


def test_the_dumped_sql_does_not_decide_the_kind() -> None:
    # The parameters mention "timeout", the failure itself is a permission refusal.
    assert public_error_text(PRIVILEGE_ERROR) == public_errors.NOT_ALLOWED


def test_a_correctable_database_error_keeps_its_first_line() -> None:
    raw = (
        '(psycopg2.errors.InvalidTextRepresentation) invalid input syntax for type integer: "abc"\n'
        "LINE 1: SELECT 'abc'::int\n[SQL: SELECT 'abc'::int]"
    )
    assert public_error_text(raw) == 'invalid input syntax for type integer: "abc"'


@pytest.mark.parametrize(
    "message",
    [
        "Ontology contract incomplete",
        "Sync needs attention",
        "API returned HTTP 500",
        "",
    ],
)
def test_messages_written_for_people_pass_through(message: str) -> None:
    assert public_error_text(message) == message


def test_only_error_fields_are_rewritten() -> None:
    payload = {
        "error_message": PRIVILEGE_ERROR,
        "counts": {"status_message": TRACEBACK, "processed_files": 3},
        "recent_errors": [DRIVE_RATE_LIMIT, "Row 4 has no id"],
        "error_samples": [{"message": TRACEBACK, "traceback": TRACEBACK, "row_index": 2}],
        "cells": {"notes": TRACEBACK},
        "name": PRIVILEGE_ERROR,
    }
    scrubbed = scrub_error_fields(payload)

    assert scrubbed["error_message"] == public_errors.NOT_ALLOWED
    assert scrubbed["counts"]["status_message"] == public_errors.UNREACHABLE
    assert scrubbed["counts"]["processed_files"] == 3
    assert scrubbed["recent_errors"] == [public_errors.RATE_LIMITED, "Row 4 has no id"]
    assert scrubbed["error_samples"][0]["message"] == public_errors.UNREACHABLE
    assert scrubbed["error_samples"][0]["traceback"] == public_errors.UNREACHABLE
    assert scrubbed["error_samples"][0]["row_index"] == 2
    # A person's own content is returned as written.
    assert scrubbed["cells"]["notes"] == TRACEBACK
    assert scrubbed["name"] == PRIVILEGE_ERROR


@pytest.mark.parametrize(
    ("kind", "expected"),
    [
        ("InsufficientPrivilege", public_errors.NOT_ALLOWED),
        ("QueryCanceled", public_errors.TOO_SLOW),
        ("RuntimeError", None),
    ],
)
def test_an_error_class_name_maps_to_advice_or_nothing(kind: str, expected: str | None) -> None:
    assert public_errors.advice_for_kind(kind) == expected


def test_camel_case_error_keys_are_rewritten_too() -> None:
    payload = {"errorMessage": PRIVILEGE_ERROR, "failureReason": TRACEBACK, "rowText": TRACEBACK}

    scrubbed = scrub_error_fields(payload)

    assert scrubbed["errorMessage"] == public_errors.NOT_ALLOWED
    assert not public_errors.looks_raw(scrubbed["failureReason"])
    assert scrubbed["rowText"] == TRACEBACK


def test_secrets_in_withheld_text_are_redacted_from_the_log(
    caplog: pytest.LogCaptureFixture,
) -> None:
    raw = f"{TRACEBACK}\nAuthorization: Bearer ya29.a0AfH6SMBsecretsecretsecret"
    body = json.dumps({"error": raw}).encode("utf-8")

    with caplog.at_level("WARNING", logger="backend.core.public_errors"):
        scrub_json_body(body, source="/api/x")

    assert "ya29.a0AfH6SMBsecretsecretsecret" not in caplog.text


def test_a_clean_body_is_not_reparsed() -> None:
    assert scrub_json_body(b'{"error_message": "Sync needs attention"}', source="/x") is None
    assert scrub_json_body(b'{"rows": [["psycopg2 notes"]]}', source="/x") is None


def test_withheld_raw_text_is_logged_in_full_for_support(
    caplog: pytest.LogCaptureFixture,
) -> None:
    from backend.core.middleware.correlation_id import _current_correlation_id

    body = json.dumps({"error_message": PRIVILEGE_ERROR}).encode("utf-8")
    token = _current_correlation_id.set("req-123")
    try:
        with caplog.at_level("WARNING", logger="backend.core.public_errors"):
            scrub_json_body(body, source="/api/jobs/1")
    finally:
        _current_correlation_id.reset(token)

    [record] = caplog.records
    assert "/api/jobs/1" in record.getMessage()
    assert "correlation_id=req-123" in record.getMessage()
    assert repr(PRIVILEGE_ERROR) in record.getMessage()
    assert "\n" not in record.getMessage()


def _app() -> FastAPI:
    app = FastAPI()
    app.add_middleware(PublicErrorMiddleware)

    @app.get("/job")
    def job() -> dict:
        return {"status": "failed", "error_message": PRIVILEGE_ERROR}

    @app.get("/explicit")
    def explicit() -> JSONResponse:
        return JSONResponse({"runs": [{"terminal_error_summary": TRACEBACK}]})

    @app.get("/refused")
    def refused() -> None:
        raise HTTPException(status_code=400, detail=DRIVE_RATE_LIMIT)

    @app.get("/stream")
    def stream() -> StreamingResponse:
        def chunks():
            yield b'{"error": "'
            yield b'partial"}'

        return StreamingResponse(chunks(), media_type="application/json")

    @app.get("/text")
    def text_body():
        from fastapi.responses import PlainTextResponse

        return PlainTextResponse("plain")

    return app


@pytest.mark.parametrize("path", ["/job", "/explicit", "/refused"])
def test_every_json_answer_is_checked(path: str) -> None:
    response = TestClient(_app()).get(path)
    _assert_public(response.text)
    assert int(response.headers["content-length"]) == len(response.content)
    json.loads(response.content)


def test_status_codes_and_other_bodies_are_unchanged() -> None:
    client = TestClient(_app())
    assert client.get("/refused").status_code == 400
    assert client.get("/refused").json()["detail"] == public_errors.RATE_LIMITED
    assert client.get("/stream").json() == {"error": "partial"}
    assert client.get("/text").text == "plain"


def test_streamed_events_are_checked_too() -> None:
    frame = format_sse("update", {"status": "failed", "error_message": PRIVILEGE_ERROR})

    _assert_public(frame)
    data = json.loads(frame.split("data: ", 1)[1])
    assert data["error_message"] == public_errors.NOT_ALLOWED
    assert format_sse("ping", {}) == "event: ping\ndata: {}\n\n"


def test_the_platform_app_installs_the_guard() -> None:
    from backend.main import app

    assert PublicErrorMiddleware in {entry.cls for entry in app.user_middleware}
