from __future__ import annotations

import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.contract

ROOT = Path(__file__).resolve().parents[4]
ADMIN_ROUTE_FILES = (
    ROOT / "frontend/src/App.tsx",
    ROOT / "frontend/src/AdminRouteEntries.tsx",
)
ENTERPRISE_ROUTES = ROOT / "frontend/src/modules/enterprise/adminRoutes.tsx"
ADMIN_NAV_TS = ROOT / "frontend/src/modules/admin/adminNav.ts"
ACCESS_NAV_TS = ROOT / "frontend/src/modules/admin/adminAccessNav.ts"

LEGACY_ADMIN_REDIRECTS = {
    "/admin/entity-graph-revisions",
    "/admin/entity-resolution",
    "/admin/entity-types",
    "/admin/ontology-fact-review",
    "/admin/ontology-migration",
    "/admin/ontology-owl",
    "/admin/ontology-snapshots",
    "/admin/relationship-types",
    # The admin ontology shells were replaced by the Ontology Studio
    # workspace; these routes launch (or create) the project's studio and
    # forward the legacy section/tab deep link.
    "/admin/ontology-studio",
    "/admin/ontology-vocabulary",
    "/admin/ontology-curation",
    "/admin/ontology-completeness",
}

# Redirect elements are a plain <Navigate replace />, a helper that renders
# one while preserving the incoming query string, or a *Launcher component
# (the convention for shells replaced by workspaces: the launcher resolves
# the owning workspace before navigating, as the Ontology Studio does).
REDIRECT_ELEMENT_MARKERS = ("<Navigate", "<RedirectToAdminTab")
_REDIRECT_ELEMENT_RE = re.compile(r"<\w+Launcher\b")


def _is_redirect_element(element: str) -> bool:
    return any(marker in element for marker in REDIRECT_ELEMENT_MARKERS) or bool(
        _REDIRECT_ELEMENT_RE.search(element)
    )


def _admin_routes(*, include_enterprise: bool = False) -> dict[str, str]:
    routes: dict[str, str] = {}
    route_files = ADMIN_ROUTE_FILES + ((ENTERPRISE_ROUTES,) if include_enterprise else ())
    for route_file in route_files:
        text = route_file.read_text()
        for match in re.finditer(
            r'<Route\s+path="(?P<path>/admin[^"]*)"\s+element=\{(?P<element>.*?)\}\s*/>',
            text,
            flags=re.DOTALL,
        ):
            routes[match.group("path")] = match.group("element")
    return routes


def _admin_nav_paths() -> set[str]:
    text = ADMIN_NAV_TS.read_text()
    assert 'import { ACCESS_ADMIN_NAV_GROUP } from "./adminAccessNav"' in text
    assert "  ACCESS_ADMIN_NAV_GROUP," in text
    access_nav = ACCESS_NAV_TS.read_text()
    if 'import { AI_SETTINGS_PATH } from "@/api/aiNotConfigured"' in access_nav:
        source = (ROOT / "frontend/src/api/aiNotConfigured.ts").read_text()
        literal = re.search(r'export const AI_SETTINGS_PATH = ("/admin/[^"]+");', source)
        assert literal, "AI_SETTINGS_PATH must resolve to an admin route"
        access_nav = re.sub(r"\bpath:\s*AI_SETTINGS_PATH\b", f"path: {literal[1]}", access_nav)
    text += access_nav
    return set(re.findall(r'path:\s*"(/admin[^"]*)"', text))


def test_top_level_admin_pages_are_discoverable_in_admin_nav() -> None:
    routes = _admin_routes()
    nav_paths = _admin_nav_paths()
    nav_paths.add("/admin")

    missing = []
    for route, element in routes.items():
        if ":" in route:
            continue
        if route in LEGACY_ADMIN_REDIRECTS:
            assert _is_redirect_element(element)
            continue
        if route not in nav_paths:
            missing.append(route)

    assert missing == []


def test_admin_nav_entries_have_registered_routes() -> None:
    # Nav entries include enterprise pages; their mounted fragment is a separate file.
    routes = _admin_routes(include_enterprise=True)
    nav_paths = _admin_nav_paths()
    nav_paths.add("/admin")

    missing_routes = sorted(path for path in nav_paths if path not in routes)

    assert missing_routes == []


def test_enterprise_route_inventory_is_mounted() -> None:
    entries = ADMIN_ROUTE_FILES[1].read_text()
    assert 'import { ENTERPRISE_ADMIN_ROUTES } from "@/modules/enterprise/adminRoutes"' in entries
    assert "{ENTERPRISE_ADMIN_ROUTES}" in entries
    assert _admin_routes(include_enterprise=True).keys() > _admin_routes().keys()
