"""The course world file and the local-only guard, shared by the seed and staging scripts.

Standard library only, so ``stage_scenes.py`` can use it without the backend.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

WORLD_PATH = Path(__file__).with_name(".world.json")
# The demo film's world, Alder Point Controls, seeded beside the course world.
DEMO_WORLD_PATH = Path(__file__).with_name(".demo-world.json")
LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}


def require_local(url: str, what: str) -> None:
    """Exit unless ``url`` is on this machine. Course data is never written elsewhere."""

    host = urlparse(url).hostname
    if host not in LOCAL_HOSTS:
        sys.exit(f"Refusing to {what} on non-local host {host!r}.")


def read_world(path: Path = WORLD_PATH) -> dict[str, Any]:
    return json.loads(path.read_text())


def write_world(world: dict[str, Any], path: Path = WORLD_PATH) -> None:
    """Write the world file readable by its owner only, never briefly world-readable.

    It holds the personas' generated passwords.
    """

    path.unlink(missing_ok=True)
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w") as world_file:
        world_file.write(json.dumps(world, indent=2) + "\n")
