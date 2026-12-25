"""Create this install's generated secrets on first boot, once.

Usage:
    python -m backend.scripts.ops.ensure_secret_key

Writes a random key to the path in ``LODGE_SECRET_KEY_DEFAULT_FILE`` when that
file does not exist. ``backend.core.settings.config_secrets`` reads the file only
when no ``LODGE_SECRET_KEY``, ``LODGE_SECRET_KEY_FILE`` or
``LODGE_SECRET_KEY_REF`` is set, so nothing is generated when one is. The token
the API and the realtime service share works the same way, under
``LODGE_REALTIME_SERVICE_TOKEN``.

Runs before any other Lodge process and must not import ``backend.config``,
which refuses to load without a key.
"""

from __future__ import annotations

import os
import secrets
import sys
import tempfile
from collections.abc import Mapping
from pathlib import Path


def ensure_secret_key(env: Mapping[str, str], name: str = "LODGE_SECRET_KEY") -> bool:
    """Return True only when a new value was written for the setting ``name``."""
    default_file = env.get(f"{name}_DEFAULT_FILE", "").strip()
    if not default_file or any(
        env.get(source, "").strip() for source in (name, f"{name}_FILE", f"{name}_REF")
    ):
        return False
    path = Path(default_file)
    if path.exists():
        return False
    # Link a finished file into place: a reader never sees a partial key, and a
    # concurrent first boot cannot replace a key another process already uses.
    fd, temp_name = tempfile.mkstemp(dir=path.parent, prefix=".secret-key-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(secrets.token_urlsafe(64))
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temp_name, 0o400)
        try:
            os.link(temp_name, path)
        except FileExistsError:
            return False
    finally:
        os.unlink(temp_name)
    return True


def main() -> int:
    if ensure_secret_key(os.environ):
        print("Generated a secret key for this install. Back it up with the database.")
    ensure_secret_key(os.environ, "LODGE_REALTIME_SERVICE_TOKEN")
    return 0


if __name__ == "__main__":
    sys.exit(main())
