"""The admin UI's tenant-capability vocabulary is the backend's, exactly.

``frontend/src/modules/admin/adminAccess.ts`` names the tenant capabilities each
admin page, nav entry, and control answers to. TypeScript rejects a rule naming a
capability missing from that list, so the list is the whole vocabulary the UI can
speak. If it drifted from ``TENANT_CAPABILITIES`` the UI would either be unable to
express a real gate (a new capability) or keep showing a page for one that no
longer exists. Both are silent: nothing at runtime compares the two.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from backend.core.authz.capabilities import TENANT_CAPABILITIES

pytestmark = pytest.mark.contract

REPO_ROOT = Path(__file__).resolve().parents[4]
MIRROR_PATH = REPO_ROOT / "frontend" / "src" / "modules" / "admin" / "adminAccess.ts"


def _frontend_capabilities() -> set[str]:
    source = MIRROR_PATH.read_text()
    match = re.search(r"export const TENANT_CAPABILITIES = \[(.*?)\] as const;", source, re.S)
    assert match, f"TENANT_CAPABILITIES array not found in {MIRROR_PATH}"
    return set(re.findall(r'"([^"]+)"', match.group(1)))


def test_frontend_mirror_matches_backend_tenant_capabilities() -> None:
    frontend = _frontend_capabilities()
    backend = {str(capability) for capability in TENANT_CAPABILITIES}
    assert frontend == backend, (
        "frontend/src/modules/admin/adminAccess.ts TENANT_CAPABILITIES drifted from "
        f"backend TENANT_CAPABILITIES. Missing in frontend: {sorted(backend - frontend)}; "
        f"unknown to backend: {sorted(frontend - backend)}"
    )
