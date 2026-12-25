"""Which upload-check failures are worth another attempt."""

import pytest
from azure.core.exceptions import (
    HttpResponseError,
    IncompleteReadError,
    ServiceRequestError,
    ServiceResponseError,
)
from sqlalchemy.exc import OperationalError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError

from backend.core.runtime import RunCancellationRequested, RunLeaseLost
from backend.core.runtime.transient import failure_record, is_transient_failure
from backend.core.security.malware import MalwareDetectedError, MalwareScanError
from backend.modules.object_storage.base import ObjectStorageError
from backend.workers.documents.file_upload import FINAL_FAILURES


def caused(error: BaseException, cause: BaseException) -> BaseException:
    error.__cause__ = cause
    return error


def http(status: int) -> HttpResponseError:
    error = HttpResponseError("storage said no")
    error.status_code = status
    return error


@pytest.mark.parametrize(
    "error",
    [
        TimeoutError("timed out"),
        ConnectionResetError("reset by peer"),
        BrokenPipeError(),
        ServiceRequestError("no route"),
        ServiceResponseError("Connection aborted"),
        IncompleteReadError("short body"),
        OperationalError("UPDATE", {}, Exception("server closed the connection")),
        PoolTimeoutError("QueuePool limit reached"),
        http(503),
        http(429),
        caused(ObjectStorageError("Azure download failed"), ServiceResponseError("read timeout")),
        caused(RuntimeError("wrapper"), caused(ValueError("inner"), TimeoutError())),
    ],
    ids=repr,
)
def test_connection_level_failures_are_retried(error):
    assert is_transient_failure(error)


@pytest.mark.parametrize(
    "error",
    [
        ValueError("bad header"),
        http(404),
        http(403),
        ObjectStorageError("decryption failed"),
        caused(MalwareScanError("File safety check timed out"), TimeoutError()),
        caused(MalwareDetectedError("blocked"), TimeoutError()),
        caused(PermissionError("no longer has access"), TimeoutError()),
        caused(RunCancellationRequested("cancelled"), TimeoutError()),
        caused(RunLeaseLost("superseded"), TimeoutError()),
    ],
    ids=repr,
)
def test_final_outcomes_are_not_retried(error):
    assert not is_transient_failure(error, final=FINAL_FAILURES)


def test_a_cause_cycle_terminates():
    first, second = RuntimeError("a"), RuntimeError("b")
    first.__cause__, second.__cause__ = second, first
    assert not is_transient_failure(first)


def test_failure_record_keeps_cause_types_and_bounds_text():
    error = caused(ObjectStorageError("x" * 2000), ServiceResponseError("read timeout"))

    record = failure_record(error, attempt=2)

    assert record["type"] == "ObjectStorageError" and record["attempt"] == 2
    assert len(record["message"]) == 500
    assert record["causes"] == ["azure.core.exceptions.ServiceResponseError"]


def test_failure_record_never_keeps_a_signed_url_query():
    error = TimeoutError(
        "PUT https://acct.blob.core.windows.net/q/scans/x?comp=block&sig=SECRET%3D timed out"
    )

    message = failure_record(error)["message"]

    assert "SECRET" not in message
    assert message == "PUT https://acct.blob.core.windows.net/q/scans/x?<redacted> timed out"


def test_failure_record_drops_sql_statement_and_parameters():
    error = OperationalError(
        "UPDATE uploads SET note=%(note)s", {"note": "private"}, Exception("x")
    )

    message = failure_record(error)["message"]

    assert "private" not in message and "UPDATE" not in message
