"""Build source distributions inside the isolated package sandbox."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

from backend.core.sandbox import os_launch
from backend.core.sandbox.egress_broker import default_socket_path
from backend.core.sandbox.package_inventory import inventory
from backend.core.sandbox.package_proxy import RegistryBroker
from backend.core.sandbox.package_requirements import parse_requirements
from backend.core.sandbox.package_resolver import PackageResolutionError, _validate_lock


def build_requirements(
    requirements: list[str], *, target: Path, cancel_event: threading.Event | None = None
) -> str:
    """Resolve and install packages with build hooks confined to a sandbox."""
    parsed = parse_requirements(requirements)
    if not parsed or target.exists():
        raise PackageResolutionError("invalid package build request")
    with tempfile.TemporaryDirectory(prefix="lodge-package-build-") as temp:
        root = Path(temp)
        runner = root / "package_build_runner.py"
        shutil.copyfile(Path(__file__).with_name("package_build_runner.py"), runner)
        shutil.copyfile(Path(__file__).with_name("package_proxy.py"), root / "package_proxy.py")
        shutil.copyfile(
            Path(__file__).with_name("package_inventory.py"), root / "package_inventory.py"
        )
        source = root / "requirements.in"
        source.write_text("\n".join(map(str, parsed)) + "\n", encoding="utf-8")
        lock = root / "requirements.lock"
        packages = root / "site-packages"
        inventory_path = root / "inventory.json"
        socket_path = default_socket_path()
        try:
            with RegistryBroker(socket_path):
                completed = os_launch.run_sandboxed_subprocess(
                    [
                        sys.executable,
                        str(runner),
                        "--broker",
                        str(socket_path),
                        "--requirements",
                        str(source),
                        "--lock",
                        str(lock),
                        "--target",
                        str(packages),
                        "--inventory",
                        str(inventory_path),
                    ],
                    writable_root=root,
                    workdir=root,
                    env={"PATH": "/usr/local/bin:/usr/bin:/bin", "LANG": "C.UTF-8"},
                    timeout=300,
                    extra_binds=[socket_path],
                    require_bwrap=True,
                    cancel_event=cancel_event,
                )
        except (os_launch.SandboxUnavailableError, subprocess.TimeoutExpired) as exc:
            raise PackageResolutionError(
                "isolated package build is unavailable or timed out"
            ) from exc
        if completed.returncode:
            raise PackageResolutionError(
                completed.stderr.strip() or "isolated package build failed"
            )
        if not lock.is_file() or not packages.is_dir() or not inventory_path.is_file():
            raise PackageResolutionError("isolated package build returned incomplete output")
        if lock.stat().st_size > 4 * 1024**2 or inventory_path.stat().st_size > 64 * 1024**2:
            raise PackageResolutionError("isolated package build metadata is too large")
        contents = lock.read_text(encoding="utf-8")
        _validate_lock(contents)
        try:
            expected = json.loads(inventory_path.read_text(encoding="utf-8"))
            if expected != inventory(packages):
                raise PackageResolutionError(
                    "isolated package build output failed integrity verification"
                )
        except (OSError, ValueError) as exc:
            raise PackageResolutionError("isolated package build output is invalid") from exc
        shutil.move(str(packages), str(target))
        return contents
