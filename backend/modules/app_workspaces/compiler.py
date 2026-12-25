"""Run the workspace compiler in a separate, cancellable process."""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import tempfile
import time
from pathlib import Path
from threading import BoundedSemaphore
from typing import Any, Callable

JOB_TYPE = "app_publication_build"

_REPO_ROOT = Path(__file__).resolve().parents[3]
_COMPILER = _REPO_ROOT / "build/app-compiler/app-compiler.cjs"
# JSON escapes can expand a 20 MiB output to six times its original size.
_MAX_RESULT_BYTES = 128 * 1024 * 1024
_MAX_ERROR_BYTES = 16 * 1024 * 1024
_BUILD_TIMEOUT_SECONDS = 180
_SYNTAX_CHECK = Path(__file__).with_name("check_source_syntax.cjs")
_SCRIPT_SUFFIXES = (".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs")
_syntax_slots = BoundedSemaphore(2)


class AppBuildError(RuntimeError):
    """The saved app could not be built."""


class AppBuildCancelled(AppBuildError):
    """The person cancelled the build."""


class AppSyntaxCheckUnavailable(RuntimeError):
    """The server could not check the proposed source."""


def _node_environment(node: str) -> dict[str, str]:
    module_path = _REPO_ROOT / "node_modules"
    if not (module_path / "esbuild-wasm").is_dir():
        module_path = _REPO_ROOT / "frontend/node_modules"
    return {
        "PATH": f"{Path(node).parent}{os.pathsep}{os.defpath}",
        "NODE_PATH": str(module_path),
        "NODE_OPTIONS": "--max-old-space-size=768",
    }


def check_changed_script_syntax(before: dict[str, str], after: dict[str, str]) -> None:
    """Parse changed scripts without resolving imports or executing app code."""
    changed = {
        path: source
        for path, source in after.items()
        if path.endswith(_SCRIPT_SUFFIXES) and source != before.get(path)
    }
    if not changed:
        return
    node = shutil.which("node")
    if node is None or not _syntax_slots.acquire(blocking=False):
        raise AppSyntaxCheckUnavailable("App source validation is unavailable. Retry the update.")
    try:
        result = subprocess.run(  # noqa: S603 -- fixed script, source is passed as data
            [node, str(_SYNTAX_CHECK)],
            input=json.dumps(changed),
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            env=_node_environment(node),
            cwd=_REPO_ROOT,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise AppSyntaxCheckUnavailable(
            "App source validation is unavailable. Retry the update."
        ) from exc
    finally:
        _syntax_slots.release()
    if result.returncode == 1 and result.stdout:
        raise ValueError(result.stdout)
    if result.returncode:
        raise AppSyntaxCheckUnavailable("App source validation is unavailable. Retry the update.")


def compile_saved_app(
    source_files: dict[str, str],
    dependencies: dict[str, str],
    *,
    cancelled: Callable[[], bool],
) -> dict[str, Any]:
    """Compile saved source without running it; stop the entire process group on cancel."""
    node = shutil.which("node")
    if node is None or not _COMPILER.is_file():
        raise AppBuildError("The app compiler is not installed on this deployment.")
    data = json.dumps({"source_files": source_files, "dependencies": dependencies}).encode()
    with (
        tempfile.TemporaryFile() as stdin,
        tempfile.TemporaryFile() as stdout,
        tempfile.TemporaryFile() as stderr,
    ):
        stdin.write(data)
        stdin.seek(0)
        try:
            proc = subprocess.Popen(  # noqa: S603 -- fixed executable and arguments, no shell
                [node, str(_COMPILER)],
                stdin=stdin,
                stdout=stdout,
                stderr=stderr,
                env=_node_environment(node),
                cwd=_REPO_ROOT,
                start_new_session=True,
            )
        except OSError as exc:
            raise AppBuildError("The app compiler could not start.") from exc
        started = time.monotonic()
        try:
            while proc.poll() is None:
                if cancelled():
                    raise AppBuildCancelled("The app build was cancelled.")
                if time.monotonic() - started > _BUILD_TIMEOUT_SECONDS:
                    raise AppBuildError("The app build exceeded its time limit.")
                if (
                    os.fstat(stdout.fileno()).st_size > _MAX_RESULT_BYTES
                    or os.fstat(stderr.fileno()).st_size > _MAX_ERROR_BYTES
                ):
                    raise AppBuildError("The app compiler exceeded its output limit.")
                time.sleep(1)
            if cancelled():
                raise AppBuildCancelled("The app build was cancelled.")
            stdout.seek(0)
            stderr.seek(0)
            if os.fstat(stderr.fileno()).st_size > _MAX_ERROR_BYTES:
                raise AppBuildError("The app compiler exceeded its output limit.")
            if proc.returncode:
                raise AppBuildError(
                    stderr.read().decode("utf-8", errors="replace") or "The app build failed."
                )
            if os.fstat(stdout.fileno()).st_size > _MAX_RESULT_BYTES:
                raise AppBuildError("The app compiler exceeded its output limit.")
            try:
                result = json.load(stdout)
            except (ValueError, UnicodeDecodeError) as exc:
                raise AppBuildError("The app compiler returned an invalid result.") from exc
            if (
                not isinstance(result, dict)
                or not isinstance(result.get("javascript"), str)
                or not isinstance(result.get("css"), str)
                or not isinstance(result.get("warnings"), list)
                or not all(isinstance(w, str) for w in result["warnings"])
            ):
                raise AppBuildError("The app compiler returned an invalid result.")
            return result
        finally:
            if proc.poll() is None:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    # The process exited between poll and kill.
                    pass
            proc.wait()
