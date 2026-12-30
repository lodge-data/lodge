"""Entry point for a single supervised workbook or SQL read.

This file is executed directly so the Redis lease is checked before importing
the application and its larger dependencies. Input is an internal pipe, not a
network-facing pickle endpoint.
"""

from __future__ import annotations

import io
import json
import logging
import os
import pickle
import sys
from collections.abc import Buffer
from pathlib import Path
from typing import Any

_MAX_HEADER = 16384
_MAX_INPUT = 2 * 1024 * 1024
_MAX_OUTPUT = 32 * 1024 * 1024
_MAX_RESULT_BYTES = 16 * 1024 * 1024
# Measured on a 4-CPU API replica with the allocator limits below:
# importing the application and opening a DuckDB table read needs between
# 1.5 and 1.75 GiB of address space while staying near 650 MiB resident, so a
# 1.5 GiB ceiling aborted every table read before it returned a row. The same
# read needed over 2.1 GiB on a 24-CPU host with Python 3.13.
MAX_ADDRESS_SPACE_BYTES = 2560 * 1024 * 1024
_M_ARENA_MAX = -8
_READER_MALLOC_ARENAS = 2
logger = logging.getLogger(__name__)

_VERIFY = """
local t = redis.call('TIME')
local now = t[1] * 1000 + math.floor(t[2] / 1000)
for i = 1, #KEYS do
  local expiry = redis.call('ZSCORE', KEYS[i], ARGV[1])
  if not expiry or tonumber(expiry) <= now then return 0 end
end
for i = 1, #KEYS do
  redis.call('ZADD', KEYS[i], 'XX', now + tonumber(ARGV[2]), ARGV[1])
  redis.call('PEXPIRE', KEYS[i], ARGV[2])
end
return 1
"""


class _ResponseLimitError(ValueError):
    pass


class _ReaderInputError(ValueError):
    """An internal request was rejected with a safe, fixed message."""


def limit_malloc_arenas() -> None:
    import ctypes

    if ctypes.CDLL(None).mallopt(_M_ARENA_MAX, _READER_MALLOC_ARENAS) != 1:
        raise OSError("Reader allocator arena limit could not be applied")


def limit_library_threads() -> None:
    """One thread and the system allocator; libraries read these when imported."""
    for name in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS"):
        os.environ[name] = "1"
    # glibc and Arrow's jemalloc reserve address space per thread and per core,
    # which an address-space ceiling counts even when it is never touched.
    os.environ["ARROW_DEFAULT_MEMORY_POOL"] = "system"


def _set_reader_memory_limits() -> None:
    """Bound a Linux reader before importing the application or data libraries."""
    if sys.platform != "linux":
        return
    import resource

    limit_library_threads()
    limit_malloc_arenas()
    soft, hard = resource.getrlimit(resource.RLIMIT_AS)
    limits = [MAX_ADDRESS_SPACE_BYTES]
    limits.extend(value for value in (soft, hard) if value != resource.RLIM_INFINITY)
    cap = min(limits)
    if cap <= 0:
        raise ValueError("Reader address-space limit is invalid")
    resource.setrlimit(resource.RLIMIT_AS, (cap, cap))


class _LimitedBuffer(io.BytesIO):
    def write(self, data: Buffer, /) -> int:
        if self.tell() + memoryview(data).nbytes > _MAX_OUTPUT:
            raise _ResponseLimitError("Reader response exceeds its byte budget.")
        return super().write(data)


def _check_result_bytes(result: object) -> None:
    size = 0
    for chunk in json.JSONEncoder(default=str).iterencode(result):
        size += len(chunk.encode("utf-8"))
        if size > _MAX_RESULT_BYTES:
            raise _ResponseLimitError("Reader response exceeds its byte budget.")


def _prime_reader_connection(connection: Any, _record: Any) -> None:
    """Bound connection-time checks before they issue their first query."""
    # Role validation rolls back its transaction, so commit session settings
    # independently on this new connection before the role check starts.
    previous_autocommit = connection.autocommit
    connection.autocommit = True
    try:
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT set_config('statement_timeout', CASE "
                "WHEN current_setting('statement_timeout')::interval = interval '0' "
                "OR current_setting('statement_timeout')::interval > interval '15 seconds' "
                "THEN '15000ms' ELSE current_setting('statement_timeout') END, false), "
                "set_config('idle_in_transaction_session_timeout', CASE "
                "WHEN current_setting('idle_in_transaction_session_timeout')::interval "
                "= interval '0' "
                "OR current_setting('idle_in_transaction_session_timeout')::interval "
                "> interval '10 seconds' "
                "THEN '10000ms' ELSE "
                "current_setting('idle_in_transaction_session_timeout') END, false)"
            )
    finally:
        connection.autocommit = previous_autocommit


def _reader_engine(database_url: str, application_name: str, *, debug: bool) -> Any:
    from sqlalchemy import event
    from sqlalchemy.pool import NullPool
    from sqlmodel import create_engine

    from backend.core.clients.pg_keepalives import PG_KEEPALIVE_CONNECT_ARGS
    from backend.core.db.role_validation import check_connection_role

    engine = create_engine(
        database_url,
        poolclass=NullPool,
        connect_args={
            **PG_KEEPALIVE_CONNECT_ARGS,
            "connect_timeout": 5,
            "application_name": application_name,
        },
    )
    event.listen(engine, "connect", _prime_reader_connection)
    if not debug:
        event.listen(
            engine, "connect", lambda connection, _: check_connection_role(connection, system=False)
        )
    return engine


def _work() -> dict:
    import redis

    source = sys.stdin.buffer
    raw_size = source.read(4)
    if len(raw_size) != 4:
        raise _ReaderInputError("Reader request is incomplete.")
    size = int.from_bytes(raw_size, "big")
    if not 0 < size <= _MAX_HEADER:
        raise _ReaderInputError("Reader request is invalid.")
    header = json.loads(source.read(size))
    client = redis.Redis.from_url(header["redis_url"], socket_timeout=1, socket_connect_timeout=1)
    try:
        if not client.eval(
            _VERIFY, len(header["keys"]), *header["keys"], header["token"], header["ttl_ms"]
        ):
            raise _ReaderInputError("Reader admission expired. Try again.")
    finally:
        client.close()

    raw = source.read(_MAX_INPUT + 1)
    if len(raw) > _MAX_INPUT:
        raise _ReaderInputError("Reader request exceeds its byte budget.")
    sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
    # The parent constructs this pickle and sends it over an anonymous pipe;
    # caller-supplied data arrives only as values inside that trusted envelope.
    payload = pickle.loads(raw)  # nosec B301

    from sqlmodel import Session

    from backend.config import settings
    from backend.core.agent.supervised_reads.process_context import restored_reader_context
    from backend.core.db.session import set_control_session_factory, set_session_factory
    from backend.models.registry import register_models

    settings.__dict__.update(payload["settings"])
    register_models()
    engine = _reader_engine(
        payload["database_url"], payload["application_name"], debug=settings.debug
    )

    def session_factory():
        return Session(engine)

    set_session_factory(session_factory)
    set_control_session_factory(session_factory)
    try:
        with restored_reader_context(payload["context"]):
            reader_kind = payload.get("reader_kind", "spreadsheet")
            tool: Any
            if reader_kind == "spreadsheet":
                from backend.core.agent.spreadsheet.query_tools import QuerySpreadsheetWorkspaceTool

                tool = QuerySpreadsheetWorkspaceTool(
                    session_factory,
                    payload["project_id"],
                    user_id=payload["user_id"],
                    fallback_workspace_id=payload["fallback_workspace_id"],
                    auth_user=payload["auth_user"],
                )
            elif reader_kind == "project_sql":
                from backend.core.agent.project_sql_query_tool import QueryProjectSqlTool

                tool = QueryProjectSqlTool(
                    session_factory,
                    payload["project_id"],
                    payload["tables_meta"] or [],
                    user_id=payload["user_id"],
                    auth_user=payload["auth_user"],
                )
            else:
                raise _ReaderInputError("Unknown supervised reader")
            try:
                if reader_kind == "project_sql":
                    from backend.core.db.statement_budget import statement_budget

                    with statement_budget(
                        statement_ms=15_000, total_seconds=30, idle_transaction_ms=10_000
                    ):
                        result = tool._execute_sync(payload["arguments"])
                else:
                    result = tool._execute_sync(payload["arguments"])
                _check_result_bytes(result)
            except _ResponseLimitError as exc:
                return {
                    "result": {"error": str(exc)},
                    "evidence": payload["context"]["evidence"],
                    "response_limit": True,
                }
            except Exception as exc:
                if reader_kind == "project_sql":
                    from fastapi import HTTPException

                    if isinstance(exc, HTTPException):
                        return {
                            "result": None,
                            "evidence": payload["context"]["evidence"],
                            "http_error": {
                                "status_code": exc.status_code,
                                "detail": exc.detail,
                                "headers": exc.headers,
                            },
                        }
                    logger.exception("SQL reader failed")
                    return {
                        "result": None,
                        "evidence": payload["context"]["evidence"],
                        "execution_error": f"SQL reader failed ({type(exc).__name__}).",
                    }
                result = {"error": str(exc)}
            return {
                "result": result,
                "evidence": payload["context"]["evidence"],
                "tables_meta": tool._tables_meta if reader_kind == "project_sql" else None,
            }
    finally:
        engine.dispose()


def main() -> None:
    output_fd = os.dup(sys.stdout.fileno())
    os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
    try:
        _set_reader_memory_limits()
        message = _work()
    except _ReaderInputError as exc:
        message = {"result": {"error": str(exc)}, "evidence": None}
    except Exception as exc:
        logger.error("Reader initialization failed (%s).", type(exc).__name__)
        message = {"result": {"error": "Reader could not complete the request."}, "evidence": None}
    try:
        buffer = _LimitedBuffer()
        pickle.dump(message, buffer, protocol=pickle.HIGHEST_PROTOCOL)
    except _ResponseLimitError:
        buffer = _LimitedBuffer()
        pickle.dump(
            {
                "result": {"error": "Reader response exceeds its byte budget."},
                "evidence": message.get("evidence"),
                "response_limit": True,
            },
            buffer,
        )
    with os.fdopen(output_fd, "wb") as output:
        output.write(buffer.getvalue())


if __name__ == "__main__":
    main()
