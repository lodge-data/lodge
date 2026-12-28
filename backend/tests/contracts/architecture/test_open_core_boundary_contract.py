"""Sacred contract: Lodge core must remain decoupled from ``backend.enterprise``.

1. Static boundary: no non-test module outside ``backend/enterprise/`` may
   import ``backend.enterprise`` directly — all optional enterprise integration
   passes through ``backend.core.enterprise_hooks``.
2. Runtime community boot: blocking ``backend.enterprise`` via ``sys.meta_path``
   (equivalent to deleting ``backend/enterprise/`` in an open-core export) must
   still allow ``backend.main.app`` to construct cleanly, mount core routes,
   omit enterprise SSO/SCIM routes, and fail closed on enterprise gates.
"""

from __future__ import annotations

import ast
import os
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

REPO_ROOT = Path(__file__).resolve().parents[4]
BACKEND_ROOT = REPO_ROOT / "backend"
ALLOWED_BRIDGE = "backend/core/enterprise_hooks.py"


def test_core_never_imports_backend_enterprise_directly() -> None:
    offenders: list[str] = []
    for path in sorted(BACKEND_ROOT.rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        rel = path.relative_to(REPO_ROOT).as_posix()
        if rel.startswith(("backend/enterprise/", "backend/tests/")) or rel == ALLOWED_BRIDGE:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=rel)
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                if node.module == "backend.enterprise" or node.module.startswith(
                    "backend.enterprise."
                ):
                    offenders.append(f"{rel}:{node.lineno} imports {node.module}")
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name == "backend.enterprise" or alias.name.startswith(
                        "backend.enterprise."
                    ):
                        offenders.append(f"{rel}:{node.lineno} imports {alias.name}")
    assert not offenders, (
        "Core modules must not import backend.enterprise directly; route through "
        "backend.core.enterprise_hooks:\n" + "\n".join(offenders)
    )


def test_core_app_boots_cleanly_with_enterprise_package_absent() -> None:
    """Prove ``backend.main.app`` imports and constructs when ``backend.enterprise`` is absent."""
    script = """
import sys
from importlib.abc import MetaPathFinder

class _BlockEnterprise(MetaPathFinder):
    def find_spec(self, fullname, path, target=None):
        if fullname == "backend.enterprise" or fullname.startswith("backend.enterprise."):
            raise ModuleNotFoundError("backend.enterprise is not installed in community edition")
        return None

sys.meta_path.insert(0, _BlockEnterprise())

from backend.core import enterprise_hooks
assert enterprise_hooks.enterprise_enabled() is False
assert enterprise_hooks.sso_entitled() is False
assert enterprise_hooks.scim_entitled() is False
assert enterprise_hooks.enterprise_admin_entitled() is False
assert enterprise_hooks.audit_destinations_entitled() is False
assert enterprise_hooks.lodge_ai_scoring_entitled() is False
assert len(enterprise_hooks.enterprise_routers()) == 1
enterprise_hooks.forget_cached_hosts()

from backend.main import app

paths = {getattr(route, "path", "") for route in app.routes}
assert "/api/auth/login" in paths
assert "/api/auth/oidc/config" in paths
assert "/api/auth/saml/config" in paths
assert "/api/projects" in paths or any(p.startswith("/api/projects/") for p in paths)
assert any(p.startswith("/api/ontology/") for p in paths)
assert "/api/auth/oidc/authorize" not in paths
assert "/api/auth/saml/login" not in paths
assert not any(p.startswith("/api/scim/") for p in paths)

from backend.api.public_openapi import build_public_openapi
pub = build_public_openapi(app.openapi())
assert pub["paths"], "Public OpenAPI spec must not be empty in community mode"
assert not any(p.startswith("/api/admin/tenant/") for p in pub["paths"])
print("COMMUNITY_CORE_BOOT_OK", len(paths), len(pub["paths"]))
"""
    env = {
        **os.environ,
        "LODGE_EDITION": "community",
        "LODGE_SECRET_KEY": "community-test-secret-key-0123456789abcdef0123456789abcdef",
        "LODGE_DATABASE_URL": "postgresql://lodge:lodge@127.0.0.1:5432/lodge_community_boot_test",
        "LODGE_PGVECTOR_CONNECTION_STRING": (
            "postgresql://lodge:lodge@127.0.0.1:5432/lodge_community_boot_test"
        ),
    }
    proc = subprocess.run(
        [sys.executable, "-c", script],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, (
        f"Community core boot failed (exit {proc.returncode}):\n"
        f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )
    assert "COMMUNITY_CORE_BOOT_OK" in proc.stdout
