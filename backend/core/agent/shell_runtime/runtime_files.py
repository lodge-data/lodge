"""Files staged into each shell session.

The SDK speaks a tiny JSON-RPC protocol over a Unix socket. The host-side
broker owns authentication, project scope, approvals, and the real capability
implementations; authored code receives none of those credentials.
"""

from __future__ import annotations

import hashlib
import json
from functools import lru_cache
from pathlib import Path

from backend.core.agent.shell_runtime.cli_source import cli_source
from backend.core.agent.shell_runtime.sdk_codegen import render_capability_module

SDK_SOURCE = r'''"""Lodge project SDK available inside an agent shell session."""

import json
import os
import re
import socket
import sys
import inspect
import uuid

_SOCKET_ENV = "LODGE_CAPABILITY_SOCKET"
_RESULTS_ENV = "LODGE_RESULTS_DIR"
_MAX_REPLY_BYTES = 128 * 1024 * 1024


class LodgeError(RuntimeError):
    pass


class _Unset:
    def __repr__(self):
        return "UNSET"


UNSET = _Unset()


def _request(payload):
    socket_path = os.environ.get(_SOCKET_ENV, "")
    if not socket_path:
        raise LodgeError("Lodge capability broker is unavailable")
    encoded = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    connection = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        connection.connect(socket_path)
        connection.sendall(len(encoded).to_bytes(8, "big") + encoded)
        header = _recv_exact(connection, 8)
        size = int.from_bytes(header, "big")
        if size <= 0 or size > _MAX_REPLY_BYTES:
            raise LodgeError("invalid response size from Lodge capability broker")
        response = json.loads(_recv_exact(connection, size).decode("utf-8"))
    finally:
        connection.close()
    if not response.get("ok"):
        raise LodgeError(str(response.get("error") or "Lodge capability failed"))
    result = response.get("result")
    if isinstance(result, dict) and result.get("error"):
        raise LodgeError(str(result["error"]))
    return result


def _recv_exact(connection, size):
    chunks = []
    remaining = size
    while remaining:
        chunk = connection.recv(min(65536, remaining))
        if not chunk:
            raise LodgeError("Lodge capability broker closed the connection")
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)


def capabilities():
    return _request({"action": "capabilities"})


def describe(name):
    return _request({"action": "describe", "name": name})


def search(query, offset=0, limit=None):
    """Rank capabilities for ``query``; never empty, see ``relevant``."""
    return _request({"action": "search", "query": query, "offset": offset, "limit": limit})


def _save_result(name, result):
    """Save one call's complete result as JSON and index it for the shell result.

    Returns the saved path, or None when this process runs outside a shell
    command. A failed save is reported on stderr and never fails the call.
    """
    directory = os.environ.get(_RESULTS_ENV, "")
    if not directory:
        return None
    file_name = "%s-%s.json" % (re.sub(r"[^A-Za-z0-9_.-]", "_", name), uuid.uuid4().hex[:12])
    path = os.path.join(directory, file_name)
    try:
        os.makedirs(directory, exist_ok=True)
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(result, handle, indent=2, sort_keys=True, default=str)
        with open(os.path.join(directory, "index.jsonl"), "a", encoding="utf-8") as handle:
            handle.write(json.dumps({"capability": name, "file": file_name}) + "\n")
    except OSError as exc:
        print("lodge: could not save %s result: %s" % (name, exc), file=sys.stderr)
        return None
    return path


def call_saved(name, arguments=None):
    """Invoke a capability and return ``(result, saved_path)``."""
    result = _request({"action": "call", "name": name, "arguments": arguments or {}})
    return result, _save_result(name, result)


def call(name, arguments=None):
    return call_saved(name, arguments)[0]


def _invoke(name, arguments):
    return call(name, arguments)


from ._generated import CAPABILITY_DESCRIPTIONS, FUNCTIONS_BY_CAPABILITY  # noqa: E402
from ._generated import *  # noqa: E402,F403


def _signature(function):
    return str(inspect.signature(function)).replace("typing.", "")


def sdk_help(name):
    function = FUNCTIONS_BY_CAPABILITY.get(name)
    if function is None:
        raise LodgeError("unknown Lodge capability: %r" % name)
    return "from lodge_agent import %s\n%s%s\n\n%s" % (
        function.__name__,
        function.__name__,
        _signature(function),
        inspect.getdoc(function) or "",
    )


def sdk_capabilities():
    return [
        {"name": name, "function": function.__name__, "signature": _signature(function),
         "description": CAPABILITY_DESCRIPTIONS.get(name, "")}
        for name, function in FUNCTIONS_BY_CAPABILITY.items()
    ]
'''


RUNNER_SOURCE = r"""#!/usr/bin/env python3
import argparse
import json
import os
import resource
import subprocess
import sys


def _limit(name, soft, hard):
    value = getattr(resource, name, None)
    if value is not None:
        try:
            resource.setrlimit(value, (soft, hard))
        except (ValueError, OSError):
            pass


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--stdout-file", required=True)
    parser.add_argument("--stderr-file", required=True)
    parser.add_argument("--memory-mb", type=int, required=True)
    parser.add_argument("--cpu-seconds", type=int, required=True)
    parser.add_argument("--file-mb", type=int, required=True)
    parser.add_argument("--package-dir")
    parser.add_argument("command")
    args = parser.parse_args()
    if sys.platform.startswith("linux"):
        _limit("RLIMIT_AS", args.memory_mb * 1024 * 1024, args.memory_mb * 1024 * 1024)
        _limit("RLIMIT_NPROC", 128, 128)
    _limit("RLIMIT_CPU", args.cpu_seconds, args.cpu_seconds + 5)
    _limit("RLIMIT_FSIZE", args.file_mb * 1024 * 1024, args.file_mb * 1024 * 1024)
    if args.package_dir:
        os.environ["PYTHONPATH"] = os.environ.get("PYTHONPATH", "") + os.pathsep + args.package_dir
    with open(args.stdout_file, "wb") as stdout, open(args.stderr_file, "wb") as stderr:
        completed = subprocess.run(
            ["/bin/bash", "-c", args.command],
            stdin=subprocess.DEVNULL,
            stdout=stdout,
            stderr=stderr,
            check=False,
            env=os.environ,
        )
    print(json.dumps({"returncode": completed.returncode}))


if __name__ == "__main__":
    main()
"""


@lru_cache(maxsize=4)
def _generated_files(catalog: str) -> tuple[str, str, tuple[tuple[str, str], ...]]:
    """Cache only schema-derived text, never bound tools, data, or authority."""
    schemas = json.loads(catalog)
    version = hashlib.sha256(catalog.encode("utf-8")).hexdigest()
    files = []
    for schema in schemas:
        name = str(schema["name"])
        filename = "".join(char if char.isalnum() or char in "_.-" else "_" for char in name)
        files.append((f"{filename}.json", json.dumps(schema, indent=2, sort_keys=True)))
    return version, render_capability_module(schemas), tuple(files)


def _write_if_changed(path: Path, content: str) -> None:
    # Compare actual bytes: a sandbox edit must not survive behind a cached hash.
    encoded = content.encode("utf-8")
    if not path.exists() or path.read_bytes() != encoded:
        path.write_bytes(encoded)


def stage_runtime_files(runner_dir: Path, schemas: list[dict]) -> str:
    catalog = json.dumps(schemas, indent=2, sort_keys=True)
    # Preserve declaration order in typed signatures; sorted JSON is only the disk catalog.
    version, generated, schema_files = _generated_files(json.dumps(schemas))
    package = runner_dir / "python" / "lodge_agent"
    package.mkdir(parents=True, exist_ok=True)
    _write_if_changed(package / "__init__.py", SDK_SOURCE)
    _write_if_changed(package / "_generated.py", generated)
    binary_dir = runner_dir / "bin"
    binary_dir.mkdir(parents=True, exist_ok=True)
    cli = binary_dir / "lodge"
    _write_if_changed(cli, cli_source())
    cli.chmod(0o755)
    python_alias = binary_dir / "python"
    _write_if_changed(python_alias, '#!/bin/sh\nexec python3 "$@"\n')
    python_alias.chmod(0o755)
    runner = runner_dir / "shell_runner.py"
    _write_if_changed(runner, RUNNER_SOURCE)
    runner.chmod(0o755)
    docs = runner_dir.parent / "work" / ".lodge"
    docs.mkdir(parents=True, exist_ok=True)
    _write_if_changed(docs / "capabilities.json", catalog)
    _write_if_changed(docs / "sdk-version", version + "\n")
    capability_docs = docs / "capabilities"
    capability_docs.mkdir(parents=True, exist_ok=True)
    active_files = {filename for filename, _content in schema_files}
    for stale in capability_docs.glob("*.json"):
        if stale.name not in active_files:
            stale.unlink()
    for filename, content in schema_files:
        _write_if_changed(capability_docs / filename, content)
    _write_if_changed(
        docs / "README.md",
        "# Lodge shell SDK\n\n"
        "Reuse known contracts while the shell's `sdk_version` is unchanged. "
        "Search `lodge tools <query>` for unfamiliar capabilities; results are "
        "ranked by relevance with explicit pagination, and a query that matches "
        "nothing returns the nearest suggestions. Use `lodge help <name>` for an overview, "
        "`--fields <field> ...` for exact argument schemas, `--python` for complete "
        "typed help, or `--full` for the complete JSON schema. `lodge tools --full` "
        "lists all signatures and complete descriptions. Import the named capability "
        "directly from `lodge_agent` "
        "and call it with keyword arguments. For CLI calls with complex inputs, "
        "write an arguments file and use `lodge call <name> --file <path>`. The "
        "complete generated schemas are in `.lodge/capabilities/` and the "
        "combined catalog is `.lodge/capabilities.json`. Every SDK call's "
        "complete JSON result is saved under `.lodge/results/<command>/`, and "
        "the shell result lists each path in `capability_results`; inspect them "
        "with jq, rg, sed, or Python instead of printing the whole file.\n",
    )
    return version


__all__ = ["stage_runtime_files"]
