from __future__ import annotations

import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

REPO_ROOT = Path(__file__).resolve().parents[4]
ENTERPRISE_NAV_PATH = REPO_ROOT / "frontend" / "src" / "modules" / "enterprise" / "adminNav.ts"
AUTH_PAGE_PATH = (
    REPO_ROOT / "frontend" / "src" / "modules" / "enterprise" / "admin" / "AdminAuthentication.tsx"
)
ENTERPRISE_ROUTES_PATH = (
    REPO_ROOT / "frontend" / "src" / "modules" / "enterprise" / "adminRoutes.tsx"
)


def test_scim_mappings_route_is_visible_in_admin_nav() -> None:
    nav_paths = set(re.findall(r'path:\s*"([^"]+)"', ENTERPRISE_NAV_PATH.read_text()))
    assert "/admin/authentication" in nav_paths
    assert 'to="/admin/scim-mappings"' in AUTH_PAGE_PATH.read_text()
    assert 'path="/admin/scim-mappings"' in ENTERPRISE_ROUTES_PATH.read_text()
