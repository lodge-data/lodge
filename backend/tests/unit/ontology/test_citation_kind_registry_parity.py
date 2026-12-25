"""Cross-stack drift test for the citation UI registry.

Every backend ``AssetKind`` must have an entry in the frontend
``CITATION_KIND_REGISTRY`` at
``frontend/src/modules/lineage/citationSurfaces.ts``. Without an
entry, the citation UI silently degrades for that kind:
``<CitationsList />`` falls back to a JSON-dump locator, and
``AssetCitationsSection`` doesn't know whether to render anything.

The registry encodes:

- ``status``: ``"wired"`` / ``"deferred"`` / ``"none"`` — whether
  the citation panel is actually rendered for this kind today.
- ``locatorLabel``: the human name of the kind's locator unit.
- ``formatLocator``: per-kind locator formatter.

Backend-only kinds (today: ``conversation``) are exempted via
``BACKEND_ONLY_KINDS`` because the registry is typed against the
frontend's ``AssetKind`` union and can't reference kinds outside it.
"""

from __future__ import annotations

import pytest

from backend.modules.assets.types import AssetKind
from backend.tests.unit.misc._frontend_parity_helpers import (
    BACKEND_ONLY_KINDS,
    REPO_ROOT,
    extract_record_keys,
    require_files,
)

pytestmark = pytest.mark.unit

FRONTEND_REGISTRY_PATH = (
    REPO_ROOT / "frontend" / "src" / "modules" / "lineage" / "citationSurfaces.ts"
)


def _require_frontend_files() -> None:
    require_files(FRONTEND_REGISTRY_PATH)


def test_every_asset_kind_has_a_citation_registry_entry() -> None:
    _require_frontend_files()
    expected = {k.value for k in AssetKind} - BACKEND_ONLY_KINDS
    registry_keys = extract_record_keys(
        FRONTEND_REGISTRY_PATH.read_text(), "CITATION_KIND_REGISTRY"
    )
    missing = expected - registry_keys
    assert not missing, (
        f"AssetKind(s) {sorted(missing)} are registered in the backend enum "
        "(backend/modules/assets/types.py) but missing from "
        "CITATION_KIND_REGISTRY at "
        f"{FRONTEND_REGISTRY_PATH.relative_to(REPO_ROOT)}. Add an entry "
        "with `status` (`wired` | `deferred` | `none`), `locatorLabel`, "
        'and `formatLocator`. Use `status: "deferred"` with a `rationale` if '
        "the kind has a surface but the citation panel isn't slotted in "
        'yet; use `status: "none"` with a `rationale` if citations don\'t '
        "apply to this kind."
    )


def test_no_orphan_kinds_in_citation_registry() -> None:
    """Reverse direction: a registry key with no backend equivalent
    means either the backend kind was removed and the frontend wasn't
    cleaned up, or someone invented a frontend-only kind. Either way
    the registry is misleading."""
    _require_frontend_files()
    registry_keys = extract_record_keys(
        FRONTEND_REGISTRY_PATH.read_text(), "CITATION_KIND_REGISTRY"
    )
    backend_values = {k.value for k in AssetKind}
    orphans = registry_keys - backend_values
    assert not orphans, (
        f"CITATION_KIND_REGISTRY has kind(s) {sorted(orphans)} that are not "
        "in the backend AssetKind enum. Either the backend removed them "
        "(clean up the registry) or the registry invented them (remove)."
    )
