"""Cross-stack drift test for the connector library UI.

Every backend-registered connector type appears in the gallery via the
``/connectors/types`` manifest. The frontend renders each card with a
brand logo (``ConnectorLogo.tsx``) and a one-line tagline
(``connectorLibraryDescriptions.ts``). Both maps fall
back gracefully — generic plug icon, empty description — but a card
without either is visually broken.

This test fails CI if a connector ships backend-side without a matching
frontend asset entry. Catches the drift the survey called out: "the
config/CRUD UI is registry-driven, but the visual brand assets are
static maps with no enforcement that backend kinds appear there."

The frontend files are parsed with a narrow regex rather than a real
TypeScript parser — the format of these maps is stable enough that
the regex breaks only when someone deliberately reshapes the file,
which is the case we WANT this test to catch.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from backend.core.connectors.sources.registry import SourceRegistry

pytestmark = pytest.mark.unit

REPO_ROOT = Path(__file__).resolve().parents[4]
CONNECTOR_LOGO_PATH = (
    REPO_ROOT / "frontend" / "src" / "modules" / "admin" / "connectors" / "ConnectorLogo.tsx"
)
CORE_CONNECTOR_LOGOS_PATH = (
    REPO_ROOT / "frontend" / "src" / "modules" / "admin" / "connectors" / "connectorCoreLogos.tsx"
)
WORKFLOW_CONNECTOR_LOGOS_PATH = (
    REPO_ROOT
    / "frontend"
    / "src"
    / "modules"
    / "admin"
    / "connectors"
    / "connectorWorkflowLogos.tsx"
)
CONNECTOR_DESCRIPTIONS_PATH = (
    REPO_ROOT
    / "frontend"
    / "src"
    / "modules"
    / "admin"
    / "connectors"
    / "connectorLibraryDescriptions.ts"
)

# When the test runs inside the api container ``frontend/`` isn't
# mounted, so the test skips. Local CI (``make test`` from the repo
# root) and GitHub Actions both run from the host filesystem with the
# full checkout, where these files exist. The skip is intentional —
# better to surface "test couldn't read the file" via a clear skip
# than to silently pass or fail with a misleading error.
_SKIP_REASON = "frontend/ not visible in this test environment"


def _require_frontend_files() -> None:
    if (
        not CONNECTOR_LOGO_PATH.exists()
        or not CORE_CONNECTOR_LOGOS_PATH.exists()
        or not WORKFLOW_CONNECTOR_LOGOS_PATH.exists()
        or not CONNECTOR_DESCRIPTIONS_PATH.exists()
    ):
        pytest.skip(_SKIP_REASON)


def _logo_sources() -> str:
    return "\n".join(
        path.read_text()
        for path in (CONNECTOR_LOGO_PATH, CORE_CONNECTOR_LOGOS_PATH, WORKFLOW_CONNECTOR_LOGOS_PATH)
    )


def _logo_keys() -> set[str]:
    return (
        _extract_record_keys(CONNECTOR_LOGO_PATH.read_text(), "LOGOS")
        | _extract_record_keys(CORE_CONNECTOR_LOGOS_PATH.read_text(), "CORE_CONNECTOR_LOGOS")
        | _extract_record_keys(
            WORKFLOW_CONNECTOR_LOGOS_PATH.read_text(), "WORKFLOW_CONNECTOR_LOGOS"
        )
    )


def _extract_record_keys(source: str, record_name: str) -> set[str]:
    """Pull the keys from ``const <record_name>: ... = { foo: ..., bar: ... };``.

    The connector files declare both maps as top-level ``const``s with
    bare-string keys (no quotes around identifiers when they're valid
    JS names). Match that exact shape; fail loudly if the file
    reshapes so we can't find the map.
    """
    block = re.search(
        rf"const {re.escape(record_name)}[^=]*=\s*{{(.*?)}};",
        source,
        re.DOTALL,
    )
    if block is None:
        raise AssertionError(
            f"Could not locate {record_name} declaration; parser regex is "
            "out of date — the file shape changed and this drift test no "
            "longer enforces the contract. Update the regex."
        )
    body = block.group(1)
    # Match top-level keys only (depth-0 inside the body). Brand entries
    # use either bare identifiers or quoted strings; tolerate both.
    keys = set()
    for match in re.finditer(r"^\s{2}(?:\"|')?([a-z][a-z0-9_]*)(?:\"|')?:\s", body, re.M):
        keys.add(match.group(1))
    return keys


def _extract_logo_srcs(source: str) -> set[str]:
    return set(re.findall(r'src:\s*"(/connector-logos/[^"]+)"', source))


def _svg_viewbox_dimensions(source: str) -> tuple[float, float]:
    match = re.search(
        r'viewBox="[-\d.]+\s+[-\d.]+\s+([\d.]+)\s+([\d.]+)"',
        source,
    )
    if match is None:
        raise AssertionError("SVG connector logo is missing a viewBox")
    return float(match.group(1)), float(match.group(2))


def _svg_has_explicit_paint(source: str) -> bool:
    return (
        re.search(
            r'\b(?:fill|stroke)\s*(?:=|:)\s*["\']?#[0-9A-Fa-f]{3,8}',
            source,
        )
        is not None
    )


def _registered_connector_types() -> set[str]:
    return set(SourceRegistry.list_types())


def test_every_registered_connector_has_a_brand_logo() -> None:
    _require_frontend_files()
    logo_keys = _logo_keys()
    registered = _registered_connector_types()
    missing = registered - logo_keys
    assert not missing, (
        f"Connector(s) {sorted(missing)} are registered in SourceRegistry "
        f"but missing from LOGOS in {CONNECTOR_LOGO_PATH.relative_to(REPO_ROOT)}. "
        "Add a LogoSpec entry for each — gallery cards fall back to a "
        "generic plug icon without one."
    )


def test_every_registered_connector_has_a_tagline() -> None:
    _require_frontend_files()
    source = CONNECTOR_DESCRIPTIONS_PATH.read_text()
    desc_keys = _extract_record_keys(source, "LIBRARY_DESCRIPTIONS")
    registered = _registered_connector_types()
    missing = registered - desc_keys
    assert not missing, (
        f"Connector(s) {sorted(missing)} are registered in SourceRegistry "
        f"but missing from LIBRARY_DESCRIPTIONS in "
        f"{CONNECTOR_DESCRIPTIONS_PATH.relative_to(REPO_ROOT)}. "
        "Add a one-line tagline — cards render with title only without one."
    )


def test_no_orphan_brand_assets() -> None:
    """The reverse direction: a stale logo or tagline for a connector
    that's no longer registered points at incomplete deletion. Catches
    the case where a connector is removed from SourceRegistry but its
    frontend assets linger."""
    _require_frontend_files()
    logos = _logo_keys()
    descs = _extract_record_keys(CONNECTOR_DESCRIPTIONS_PATH.read_text(), "LIBRARY_DESCRIPTIONS")
    registered = _registered_connector_types()
    orphan_logos = logos - registered
    orphan_descs = descs - registered
    assert not orphan_logos, (
        f"Orphan LOGOS entries: {sorted(orphan_logos)} have brand logos "
        "but no registered connector. Remove the entry."
    )
    assert not orphan_descs, (
        f"Orphan LIBRARY_DESCRIPTIONS entries: {sorted(orphan_descs)} have "
        "taglines but no registered connector. Remove the entry."
    )


def test_referenced_brand_logos_are_visible_icon_assets() -> None:
    """Prevent connector cards from regressing to black defaults or tiny wordmarks."""
    _require_frontend_files()
    logo_srcs = _extract_logo_srcs(_logo_sources())
    assert logo_srcs, "No image-backed connector logos were found in ConnectorLogo.tsx"

    missing = []
    for src in logo_srcs:
        asset_path = REPO_ROOT / "frontend" / "public" / src.lstrip("/")
        if not asset_path.exists():
            missing.append(src)
            continue

        if asset_path.suffix != ".svg":
            continue

        svg = asset_path.read_text()
        assert _svg_has_explicit_paint(svg), (
            f"{src} does not declare a fill or stroke color. Browser default "
            "paint is black, which makes the connector gallery look broken."
        )

        width, height = _svg_viewbox_dimensions(svg)
        aspect_ratio = max(width, height) / min(width, height)
        assert aspect_ratio <= 2.0, (
            f"{src} has a {width:g}x{height:g} viewBox. Connector cards render "
            "logos in square slots, so wide wordmark artboards shrink to tiny marks."
        )

    assert not missing, f"Connector logo asset(s) missing from frontend/public: {missing}"
