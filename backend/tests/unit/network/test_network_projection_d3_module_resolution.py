"""d3-force-3d module resolution for the projection layout engine."""

from __future__ import annotations

from pathlib import Path

import pytest

from backend.core.network.projections.layout.force_node import (
    _set_default_d3_node_modules,
)

ENV_KEY = "LODGE_D3_FORCE_NODE_MODULES"


def _repo_tree(tmp_path: Path) -> Path:
    """Mimic the repo shape: a deep backend module beside frontend/."""

    package_dir = tmp_path / "frontend" / "node_modules" / "d3-force-3d"
    package_dir.mkdir(parents=True)
    layout_dir = tmp_path / "backend" / "core" / "network" / "projections" / "layout"
    module_file = layout_dir / "force_node.py"
    module_file.parent.mkdir(parents=True)
    module_file.touch()
    return module_file


def test_resolves_frontend_node_modules_from_any_module_depth(tmp_path: Path) -> None:
    module_file = _repo_tree(tmp_path)
    env: dict[str, str] = {}

    _set_default_d3_node_modules(env, search_from=module_file)

    assert env[ENV_KEY] == str(tmp_path / "frontend" / "node_modules")


def test_respects_operator_override(tmp_path: Path) -> None:
    module_file = _repo_tree(tmp_path)
    env = {ENV_KEY: "/opt/lodge/d3-modules"}

    _set_default_d3_node_modules(env, search_from=module_file)

    assert env[ENV_KEY] == "/opt/lodge/d3-modules"


def test_leaves_env_unset_when_package_absent(tmp_path: Path) -> None:
    module_file = tmp_path / "backend" / "core" / "force.py"
    module_file.parent.mkdir(parents=True)
    module_file.touch()
    env: dict[str, str] = {}

    _set_default_d3_node_modules(env, search_from=module_file)

    assert ENV_KEY not in env


def test_real_repo_resolution_finds_installed_package() -> None:
    """The actual repo layout must resolve (regression for parents[N] drift)."""

    repo_root = Path(__file__).resolve().parents[4]
    if not (repo_root / "frontend" / "node_modules" / "d3-force-3d").exists():
        pytest.skip("frontend/node_modules not installed in this environment")
    env: dict[str, str] = {}
    _set_default_d3_node_modules(env)
    assert env.get(ENV_KEY) == str(repo_root / "frontend" / "node_modules")
