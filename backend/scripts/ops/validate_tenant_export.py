"""Tenant export validation CLI.

Off-host pre-flight check for an encrypted tenant export.
Useful when the archive lives in cold storage (S3 Glacier, an
LTO tape, an off-site mirror) and the operator wants to confirm
the file + the recorded encryption key still pair without
running a full restore drill.

Usage:

    python -m backend.scripts.ops.validate_tenant_export \\
        --archive /path/to/tenant-export.zip.fernet \\
        --key /path/to/key.txt

The key flag accepts either a path to a file holding the Fernet
key, or the literal key string itself. File path is preferred —
key strings on the command line land in shell history.

Exit codes:
    0 — every gate passed
    1 — one or more gates failed (archive present, validation found a problem)
    2 — could not run (file missing, IO error)

The output is JSON so a cron wrapper can pipe it into a metrics
sink without parsing free-form text.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path
from typing import Optional

from backend.modules.tenants.export_validator import validate_archive

logger = logging.getLogger("validate_tenant_export")


def _read_key(arg: str) -> str:
    """``--key`` may be a path or a literal. Files take precedence
    so a key fragment that happens to look like a path doesn't
    accidentally get treated as one. Whitespace is stripped from
    file contents because operators commonly redirect a key into
    a text file with a trailing newline."""
    p = Path(arg)
    if p.is_file():
        return p.read_text(encoding="utf-8").strip()
    return arg


def main(argv: Optional[list[str]] = None) -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    parser = argparse.ArgumentParser(
        prog="python -m backend.scripts.ops.validate_tenant_export",
        description="Validate an encrypted Lodge tenant export archive.",
    )
    parser.add_argument(
        "--archive",
        required=True,
        help="Path to the encrypted .zip.fernet archive.",
    )
    parser.add_argument(
        "--key",
        required=True,
        help=(
            "Fernet key. May be either a path to a file holding the key or "
            "the literal key string. File path is preferred — keys on the "
            "command line land in shell history."
        ),
    )
    args = parser.parse_args(argv)

    archive_path = Path(args.archive)
    if not archive_path.is_file():
        logger.error("archive not found: %s", archive_path)
        return 2
    try:
        encrypted = archive_path.read_bytes()
    except OSError as exc:
        logger.error("could not read archive: %s", exc)
        return 2
    key = _read_key(args.key)

    report = validate_archive(encrypted, key)

    payload = {
        "archive": str(archive_path),
        "passed": report.passed,
        "archive_size_bytes": report.archive_size_bytes,
        "decrypted_size_bytes": report.decrypted_size_bytes,
        "manifest_tenant_id": report.manifest_tenant_id,
        "manifest_generated_at": report.manifest_generated_at,
        "table_count": report.table_count,
        "total_row_count": report.total_row_count,
        "checks": [{"name": c.name, "passed": c.passed, "detail": c.detail} for c in report.checks],
    }
    print(json.dumps(payload, indent=2, default=str))
    return 0 if report.passed else 1


if __name__ == "__main__":
    sys.exit(main())
