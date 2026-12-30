"""Launch governed reads under a supervised process lease."""

from __future__ import annotations

import asyncio
import io
import json
import logging
import pickle
from collections.abc import Buffer
from pathlib import Path
from typing import Any

from sqlalchemy.engine import Connection, Engine
from sqlalchemy.engine.url import make_url

from backend.config import settings
from backend.core.agent.supervised_reads.process_admission import reader_slot
from backend.core.agent.supervised_reads.process_context import capture_reader_context
from backend.core.agent.supervised_reads.process_host import (
    ReaderHostUnavailable,
    ready_host,
    run_in_host,
)
from backend.core.agent.supervised_reads.process_runner import (
    ReaderLimitError,
    ReaderResponseLimitError,
    run_reader_process,
)
from backend.core.middleware.tenant_context import get_tenant_id

_WATCHDOG_SECONDS = 30
_MAX_REQUEST = 2 * 1024 * 1024
_MAX_RESPONSE = 32 * 1024 * 1024
logger = logging.getLogger(__name__)


class _RequestBuffer(io.BytesIO):
    def write(self, data: Buffer, /) -> int:
        if self.tell() + memoryview(data).nbytes > _MAX_REQUEST:
            raise ReaderLimitError("Reader request exceeds its byte budget.")
        return super().write(data)


async def _terminate_sessions(database_url: str, name: str) -> None:
    payload = json.dumps({"database_url": database_url, "application_name": name}).encode()
    response = await run_reader_process(
        str(Path(__file__).with_name("cancel_entry.py")),
        payload,
        timeout_seconds=10,
        max_response_bytes=128,
        script=True,
    )
    if response != b"terminated":
        raise RuntimeError("Reader database termination was not confirmed.")


async def _finish_cleanup(database_url: str, name: str) -> None:
    """Finish database cleanup even if the caller repeats cancellation."""
    task = asyncio.create_task(_terminate_sessions(database_url, name))
    while not task.done():
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            continue
    task.result()


async def _run_supervised(host: Any, request: bytes) -> bytes:
    if host is not None:
        try:
            return await run_in_host(
                host,
                request,
                timeout_seconds=_WATCHDOG_SECONDS + 10,
                max_response_bytes=_MAX_RESPONSE,
            )
        except ReaderHostUnavailable:
            logger.info("Reader host was gone; starting this reader from nothing")
    return await run_reader_process(
        str(Path(__file__).with_name("watchdog_entry.py")),
        request,
        timeout_seconds=_WATCHDOG_SECONDS + 10,
        max_response_bytes=_MAX_RESPONSE,
        script=True,
    )


async def execute_isolated_reader(
    *,
    session_factory: Any,
    project_id: Any,
    user_id: Any,
    fallback_workspace_id: str | None,
    auth_user: Any,
    arguments: dict[str, Any],
    reader_kind: str = "spreadsheet",
    tables_meta: list[dict[str, Any]] | None = None,
) -> Any:
    if reader_kind not in {"spreadsheet", "project_sql"}:
        raise ValueError("Unknown supervised reader")
    if reader_kind == "spreadsheet":
        from backend.core.spreadsheets.workbook_action_budget import validate_workbook_action_shape

        validate_workbook_action_shape(arguments)
    context = capture_reader_context()
    with session_factory() as session:
        bind = session.get_bind()
        if isinstance(bind, Connection) or not isinstance(bind, Engine):
            raise ValueError("Reader requires an independent database session.")
        runtime_url = make_url(settings.database_url.replace("+asyncpg", ""))
        fields = ("drivername", "username", "host", "port", "database")
        if any(getattr(runtime_url, field) != getattr(bind.url, field) for field in fields):
            raise ValueError("Reader database does not match the runtime database.")
        database_url = runtime_url.render_as_string(hide_password=False)

    # Before the slot: its lease would run out while the application loads.
    host = await ready_host()
    async with reader_slot(
        get_tenant_id(), project_id, watchdog_seconds=_WATCHDOG_SECONDS
    ) as lease:
        name = f"lodge-{'sheet' if reader_kind == 'spreadsheet' else 'sql'}-{lease.token}"
        buffer = _RequestBuffer()
        pickle.dump(
            {
                "database_url": database_url,
                "application_name": name,
                "settings": dict(settings.__dict__),
                "context": context,
                "project_id": project_id,
                "user_id": user_id,
                "fallback_workspace_id": fallback_workspace_id,
                "auth_user": auth_user,
                "arguments": arguments,
                "reader_kind": reader_kind,
                "tables_meta": tables_meta,
            },
            buffer,
            protocol=pickle.HIGHEST_PROTOCOL,
        )
        payload = buffer.getvalue()
        header = json.dumps(
            {
                "token": lease.token,
                "keys": lease.keys,
                "ttl_ms": lease.ttl_ms,
                "redis_url": lease.redis_url,
            }
        ).encode("utf-8")
        watchdog_header = json.dumps(
            {
                "database_url": database_url,
                "application_name": name,
                "timeout_seconds": _WATCHDOG_SECONDS,
            }
        ).encode("utf-8")
        request = (
            len(watchdog_header).to_bytes(4, "big")
            + watchdog_header
            + len(header).to_bytes(4, "big")
            + header
            + payload
        )
        try:
            response = await _run_supervised(host, request)
        except BaseException as original:
            try:
                await _finish_cleanup(database_url, name)
            except Exception:
                logger.error("Reader database termination could not be confirmed")
                if not isinstance(original, asyncio.CancelledError):
                    raise RuntimeError("Reader cleanup could not be confirmed.") from original
            if isinstance(original, ReaderResponseLimitError):
                raise ReaderLimitError(str(original)) from original
            raise
        # Only the supervised child writes this anonymous pipe; it never accepts
        # a serialized response from a caller or a network endpoint.
        completed = pickle.loads(response)  # nosec B301
        evidence = context["evidence"]
        returned = completed["evidence"]
        if evidence is not None and returned is not None:
            evidence.add(list(returned.sources.values()), returned.reads, returned.exports)
            evidence.markings.update(returned.markings)
        if completed.get("response_limit"):
            raise ReaderLimitError(completed["result"]["error"])
        if completed.get("http_error") is not None:
            from fastapi import HTTPException

            raise HTTPException(**completed["http_error"])
        if completed.get("execution_error") is not None:
            raise RuntimeError(completed["execution_error"])
        if reader_kind == "project_sql":
            return completed["result"], completed.get("tables_meta")
        return completed["result"]
