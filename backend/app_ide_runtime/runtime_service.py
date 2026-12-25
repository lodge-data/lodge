"""Networkless privileged launcher service for isolated editor processes."""

from __future__ import annotations

import asyncio
import json
import logging
import os
from pathlib import Path

from backend.app_ide_runtime.launcher import RuntimeLimits, require_process_budget
from backend.app_ide_runtime.manager import AppIdeRuntimeManager

logger = logging.getLogger(__name__)


async def _serve(client: asyncio.StreamReader, writer: asyncio.StreamWriter, manager) -> None:
    try:
        raw = await asyncio.wait_for(client.readline(), timeout=5)
        if len(raw) > 4096:
            raise ValueError("request too large")
        request = json.loads(raw)
        action = request.get("action") if isinstance(request, dict) else None
        if action == "start":
            await asyncio.to_thread(manager.ensure_started, str(request.get("session_id", "")))
            response: dict[str, object] = {"ok": True}
        elif action == "health":
            response = {"ok": True, "health": await asyncio.to_thread(manager.health)}
        else:
            raise ValueError("unsupported action")
    except (OSError, RuntimeError, TypeError, ValueError, json.JSONDecodeError):
        logger.exception("IDE runtime control request failed")
        response = {"ok": False}
    writer.write(json.dumps(response, separators=(",", ":")).encode() + b"\n")
    await writer.drain()
    writer.close()
    await writer.wait_closed()


async def run() -> None:
    require_process_budget(RuntimeLimits())
    root = Path(os.environ.get("LODGE_APP_IDE_SHARED_ROOT", "/app-ide-sessions"))
    root.mkdir(parents=True, exist_ok=True)
    os.chown(root, 0, 0)
    os.chmod(root, 0o700)
    manager = AppIdeRuntimeManager(
        state_root=root,
        workspace_root=root,
        executable_root=Path("/opt/openvscode-server"),
        max_sessions=int(os.environ.get("LODGE_APP_IDE_MAX_SESSIONS", "8")),
    )
    os.chown(root, 1000, 1000)
    socket_path = root / ".runtime-control.sock"
    socket_path.unlink(missing_ok=True)
    server = await asyncio.start_unix_server(
        lambda reader, writer: _serve(reader, writer, manager),
        path=socket_path,
    )
    os.chown(socket_path, 1000, 1000)
    os.chmod(socket_path, 0o600)

    async def reap() -> None:
        while True:
            await asyncio.sleep(5)
            await asyncio.to_thread(manager.reap)

    reaper = asyncio.create_task(reap())
    try:
        async with server:
            await server.serve_forever()
    finally:
        reaper.cancel()
        manager.shutdown()
        socket_path.unlink(missing_ok=True)


if __name__ == "__main__":
    asyncio.run(run())
