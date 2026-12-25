#!/usr/bin/env python3
"""Run the reviewed deployment object-store audit in an isolated container."""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPORT_ROOT = Path("/var/lib/lodge-security/object-storage-audits")
CONTAINER = "lodge-object-storage-audit"


_CONTEXT_ENV_PREFIXES = (
    "LODGE_OBJECT_STORAGE_",
    "LODGE_MALWARE_SCAN_",
)


def campaign_context(env_values: list[str], *, week: str, script_source: str) -> str:
    """Hash only storage/scanner configuration and UTC week, not release image digests.

    Production deploys multiple times a day; hashing the worker image digest or
    release SHA caused every deploy to discard an in-progress weekly SQLite
    checkpoint and restart full-store downloads from object 0.
    """
    relevant = sorted(
        entry
        for entry in env_values
        if any(entry.startswith(prefix) for prefix in _CONTEXT_ENV_PREFIXES)
    )
    return hashlib.sha256((json.dumps(relevant) + week + script_source).encode()).hexdigest()


def launch(continue_only: bool) -> int:
    container = CONTAINER + ("-continue" if continue_only else "")
    if os.geteuid() != 0:
        raise PermissionError("Object-store audits require the root operator.")
    if REPORT_ROOT.is_symlink():
        raise PermissionError("Audit report root must not be a symlink.")
    REPORT_ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
    if REPORT_ROOT.stat().st_uid != 0:
        raise PermissionError("Audit report root must belong to root.")
    REPORT_ROOT.chmod(0o700)
    if continue_only:
        marker = REPORT_ROOT / "current.json"
        if not marker.exists():
            return 0
        if marker.is_symlink() or marker.stat().st_uid != 0 or marker.stat().st_mode & 0o077:
            raise PermissionError("Campaign marker must be private and root-owned.")
        identifier = str(uuid.UUID(json.loads(marker.read_text())["id"]))
        directory = REPORT_ROOT / identifier
        if directory.is_symlink():
            raise PermissionError("Campaign directory must not be a symlink.")
        summary = directory / "summary.json"
        if summary.exists():
            if summary.is_symlink() or summary.stat().st_uid != 0 or summary.stat().st_mode & 0o077:
                raise PermissionError("Campaign summary must be private and root-owned.")
            if json.loads(summary.read_text())["status"].startswith("completed-"):
                return 0
    metadata = json.loads(subprocess.check_output(["docker", "inspect", "lodge-worker"]))[0]
    if not metadata["State"]["Running"]:
        raise RuntimeError("The configured ingestion runtime is not running.")
    values = metadata["Config"]["Env"]
    if any("\n" in value or "\r" in value for value in values):
        raise ValueError("Multiline runtime environment cannot be transferred safely.")
    today = datetime.now(timezone.utc).date()
    week = (today - timedelta(days=(today.weekday() + 1) % 7)).isoformat()
    context = campaign_context(values, week=week, script_source=Path(__file__).read_text())
    with tempfile.TemporaryDirectory(prefix="audit-env-", dir=REPORT_ROOT.parent) as temporary:
        environment = Path(temporary) / "runtime.env"
        fd = os.open(environment, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as stream:
            stream.write("\n".join(values) + "\n")
        subprocess.run(
            [
                "docker",
                "create",
                "--rm",
                "--name",
                container,
                "--user",
                "0",
                "--read-only",
                "--cpus",
                "0.5",
                "--memory",
                "2g",
                "--cap-drop",
                "ALL",
                "--security-opt",
                "no-new-privileges",
                "--tmpfs",
                "/tmp:rw,nosuid,noexec,size=1200m",
                "--env-file",
                str(environment),
                "-v",
                f"{REPORT_ROOT}:/audit:rw",
                "--entrypoint",
                "python",
                metadata["Image"],
                "-m",
                "backend.scripts.ops.object_storage_malware_audit",
                "--report-root",
                "/audit",
                "--resume-context",
                context,
                *(["--continue-only"] if continue_only else []),
            ],
            check=True,
            stdout=subprocess.DEVNULL,
        )
    # Docker has loaded the environment; remove its plaintext file before the
    # long-running process starts, including cancellation or forced termination.
    return subprocess.run(["docker", "start", "--attach", container], check=False).returncode


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--continue-only", action="store_true")
    args = parser.parse_args(argv or [])
    if os.geteuid() != 0:
        raise PermissionError("Object-store audits require the root operator.")
    if REPORT_ROOT.is_symlink():
        raise PermissionError("Audit report root must not be a symlink.")
    REPORT_ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
    if REPORT_ROOT.stat().st_uid != 0:
        raise PermissionError("Audit report root must belong to root.")
    REPORT_ROOT.chmod(0o700)
    lock_path = REPORT_ROOT / "launcher.lock"
    if lock_path.exists() and (lock_path.stat().st_uid != 0 or lock_path.stat().st_mode & 0o077):
        raise PermissionError("Audit launch lock must be private and root-owned.")
    if lock_path.is_symlink():
        raise PermissionError("Audit launch lock must not be a symlink.")
    with os.fdopen(os.open(lock_path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600), "w") as lock:
        try:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return 0  # Another bounded operator scan owns this campaign.
        return launch(args.continue_only)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
