"""Which files the access contracts consider production code.

Several access contracts need to walk the same set, and each one growing its own
`rglob` plus skip list is how two guards end up disagreeing about whether a file
counts. The roots match ``test_project_access_ast_contract``'s: authorization is
enforced in routes, core, modules, and workers, and nowhere else.
"""

from __future__ import annotations

import functools
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[4]
BACKEND_ROOT = REPO_ROOT / "backend"
PRODUCTION_ROOTS = (
    BACKEND_ROOT / "api",
    BACKEND_ROOT / "core",
    BACKEND_ROOT / "modules",
    BACKEND_ROOT / "workers",
    BACKEND_ROOT / "enterprise",
)


@functools.cache
def production_python_files() -> tuple[Path, ...]:
    """Every production Python file, deterministically ordered."""
    found: list[Path] = []
    for root in PRODUCTION_ROOTS:
        if not root.is_dir():
            continue
        found.extend(path for path in sorted(root.rglob("*.py")) if "__pycache__" not in path.parts)
    return tuple(found)


__all__ = ["BACKEND_ROOT", "PRODUCTION_ROOTS", "REPO_ROOT", "production_python_files"]
