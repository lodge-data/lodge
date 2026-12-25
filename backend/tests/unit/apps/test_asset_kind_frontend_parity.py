"""Cross-stack drift test for AssetKind frontend parity.

Every backend AssetKind that surfaces in the user-facing asset
catalog must be mirrored in two places on the frontend:

1. ``frontend/src/modules/workspace/api.ts`` — the ``AssetKind`` type
   union. Without an entry, TypeScript can't narrow on the kind and
   the descriptor's ``kind`` field falls into the unknown path.
2. ``frontend/src/modules/workspace/assetKindMeta.ts`` — the
   ``ASSET_KIND_META`` map. Without an entry, ``getAssetKindMeta``
   silently falls back to ``UNKNOWN_KIND_META`` and the row renders
   with the label "Unknown" plus a broken click-through route to a
   nonexistent ``/assets/<id>`` URL.

``BACKEND_ONLY_KINDS`` lists kinds the backend registers but the
frontend asset catalog never displays. Add to that set (in
``_frontend_parity_helpers.py``) with a comment when a new
backend-only kind ships; this test treats those as exempt.
"""

from __future__ import annotations

import pytest

from backend.modules.assets.registry import get_kind
from backend.modules.assets.types import AssetKind
from backend.tests.unit.misc._frontend_parity_helpers import (
    BACKEND_ONLY_KINDS,
    REPO_ROOT,
    extract_record_keys,
    extract_type_union,
    require_files,
)

pytestmark = pytest.mark.unit

FRONTEND_API_PATH = REPO_ROOT / "frontend" / "src" / "modules" / "workspace" / "api.ts"
FRONTEND_META_PATH = REPO_ROOT / "frontend" / "src" / "modules" / "workspace" / "assetKindMeta.ts"


def _require_frontend_files() -> None:
    require_files(FRONTEND_API_PATH, FRONTEND_META_PATH)


def _expected_frontend_kinds() -> set[str]:
    """Backend AssetKinds that must appear on the frontend."""
    return {k.value for k in AssetKind} - BACKEND_ONLY_KINDS


def test_every_asset_kind_has_a_type_union_entry() -> None:
    _require_frontend_files()
    expected = _expected_frontend_kinds()
    union = extract_type_union(FRONTEND_API_PATH.read_text(), "AssetKind")
    missing = expected - union
    assert not missing, (
        f"AssetKind(s) {sorted(missing)} are registered in the backend "
        f"enum (backend/modules/assets/types.py) but missing from the "
        f"frontend AssetKind type union at "
        f'{FRONTEND_API_PATH.relative_to(REPO_ROOT)}. Add a `| "<kind>"` '
        "line, or add the kind to BACKEND_ONLY_KINDS in "
        "_frontend_parity_helpers.py with a comment explaining why the "
        "frontend doesn't show it."
    )


def test_every_asset_kind_has_a_meta_entry() -> None:
    _require_frontend_files()
    expected = _expected_frontend_kinds()
    meta_keys = extract_record_keys(FRONTEND_META_PATH.read_text(), "ASSET_KIND_META")
    missing = expected - meta_keys
    assert not missing, (
        f"AssetKind(s) {sorted(missing)} are registered in the backend "
        f"enum but missing from ASSET_KIND_META at "
        f"{FRONTEND_META_PATH.relative_to(REPO_ROOT)}. Add an entry with "
        "Icon, displayName, badgeClass, accentTextClass, accentBgClass, "
        "detailPath, and chatKind. Without an entry, rows of this kind "
        "render with the 'Unknown' label and a broken click-through "
        "route."
    )


def test_no_orphan_frontend_kinds_in_type_union() -> None:
    """Reverse direction: a frontend kind with no backend equivalent
    means either the backend kind was removed and the frontend wasn't
    cleaned up, or someone invented a frontend-only kind that the
    server will never emit. Either way the union is misleading and
    callers may switch on a kind the runtime never produces."""
    _require_frontend_files()
    union = extract_type_union(FRONTEND_API_PATH.read_text(), "AssetKind")
    backend_values = {k.value for k in AssetKind}
    orphans = union - backend_values
    assert not orphans, (
        f"Frontend AssetKind union has kind(s) {sorted(orphans)} that "
        "are not in the backend AssetKind enum. Either the backend "
        "removed them (clean up the frontend) or the frontend invented "
        "them (remove from the union)."
    )


def test_no_orphan_frontend_kinds_in_meta() -> None:
    _require_frontend_files()
    meta_keys = extract_record_keys(FRONTEND_META_PATH.read_text(), "ASSET_KIND_META")
    backend_values = {k.value for k in AssetKind}
    orphans = meta_keys - backend_values
    assert not orphans, (
        f"ASSET_KIND_META has kind(s) {sorted(orphans)} that are not "
        "in the backend AssetKind enum. Remove the stale entries."
    )


def test_backend_only_kinds_are_actually_backend_only() -> None:
    """Catch the case where someone adds a kind to BACKEND_ONLY_KINDS
    as an "exemption" but the frontend actually does have a meta entry
    for it. The kind should either be backend-only (no frontend meta)
    or fully mirrored — not both."""
    _require_frontend_files()
    union = extract_type_union(FRONTEND_API_PATH.read_text(), "AssetKind")
    meta_keys = extract_record_keys(FRONTEND_META_PATH.read_text(), "ASSET_KIND_META")
    backend_values = {k.value for k in AssetKind}
    leaks = sorted(
        ct
        for ct in BACKEND_ONLY_KINDS
        if ct not in backend_values or ct in union or ct in meta_keys
    )
    assert not leaks, (
        f"BACKEND_ONLY_KINDS entries {leaks} are either unknown to the "
        "backend or present on the frontend. Remove from "
        "BACKEND_ONLY_KINDS if the frontend now displays them, or fix "
        "the backend enum if they don't exist anymore."
    )
    assert all(not get_kind(kind).gallery_visible for kind in BACKEND_ONLY_KINDS)
