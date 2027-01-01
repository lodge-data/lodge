"""The app a new workspace opens with.

It shows the project's records the way a finished Lodge app does, and it is made of the
pieces every app needs (loading, formats, tables, dialogs), so a build starts by
rearranging them rather than writing them again. The source lives in ``starter/``.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

STARTER_DEPENDENCIES = {
    "lucide-react": "0.468.0",
    "react": "19.2.5",
    "react-dom": "19.2.5",
}

STARTER_DIRECTORIES = ["src", "src/components", "src/lib"]

_ROOT = Path(__file__).with_name("starter")
_APP = "src/App.tsx"
_TITLE = "const TITLE = 'App';"


@lru_cache(maxsize=1)
def _files() -> dict[str, str]:
    package = {"dependencies": STARTER_DEPENDENCIES, "private": True, "type": "module"}
    files = {"package.json": json.dumps(package, indent=2, sort_keys=True) + "\n"}
    for path in sorted(_ROOT.rglob("*")):
        if path.is_file():
            files[path.relative_to(_ROOT).as_posix()] = path.read_text(encoding="utf-8")
    return files


def starter_source(name: str | None = None) -> dict[str, str]:
    """The starting source, titled with the app's name."""
    files = dict(_files())
    if name:
        files[_APP] = files[_APP].replace(_TITLE, f"const TITLE = {json.dumps(name)};", 1)
    return files


__all__ = ["STARTER_DEPENDENCIES", "STARTER_DIRECTORIES", "starter_source"]
