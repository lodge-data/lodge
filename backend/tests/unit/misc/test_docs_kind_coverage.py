"""Cross-stack drift test for the asset-kinds docs registry.

Every backend ``AssetKind`` must have a row in ``docs/asset-kinds.md``
— the human-readable mirror of the asset-kind registry. Adding a
kind to the backend enum or the frontend ``ASSET_KIND_META`` without
documenting it lets the docs go stale; CI gates against it.

The table parser looks for one row per kind keyed on the backticked
identifier in the first column (e.g., `` `entity` ``). Backend-only
kinds are listed in a sibling "Backend-only kinds" section with a
rationale.
"""

from __future__ import annotations

import re

import pytest

from backend.modules.assets.types import AssetKind
from backend.tests.unit.misc._frontend_parity_helpers import (
    BACKEND_ONLY_KINDS,
    REPO_ROOT,
    require_files,
)

pytestmark = pytest.mark.unit

DOCS_PATH = REPO_ROOT / "docs" / "asset-kinds.md"

# Matches table rows whose first cell is a backticked identifier:
# ``| `entity` | Entity | yes | no |`` → captures ``entity``.
_TABLE_KIND_ROW_RE = re.compile(r"^\|\s*`([a-z_]+)`\s*\|", re.MULTILINE)


def _require_docs_file() -> None:
    require_files(DOCS_PATH)


def _kinds_in_docs() -> set[str]:
    return set(_TABLE_KIND_ROW_RE.findall(DOCS_PATH.read_text()))


def test_every_asset_kind_appears_in_docs() -> None:
    _require_docs_file()
    expected = {k.value for k in AssetKind}
    documented = _kinds_in_docs()
    missing = expected - documented
    assert not missing, (
        f"AssetKind(s) {sorted(missing)} are registered in the backend "
        "enum (backend/modules/assets/types.py) but missing from "
        f"{DOCS_PATH.relative_to(REPO_ROOT)}. Add a row to the main "
        "kinds table (or to the backend-only kinds table with a "
        "rationale) so the docs stay in sync with the registry."
    )


def test_no_orphan_kinds_in_docs() -> None:
    """Reverse direction: a documented kind that doesn't exist on the
    backend is stale — either the kind was removed and the docs
    weren't cleaned up, or the docs invented one. Either way, drift."""
    _require_docs_file()
    documented = _kinds_in_docs()
    backend_values = {k.value for k in AssetKind}
    orphans = documented - backend_values
    assert not orphans, (
        f"docs/asset-kinds.md has row(s) for kind(s) {sorted(orphans)} "
        "not in the backend AssetKind enum. Either the backend removed "
        "them (clean up the docs row) or the docs invented them (remove)."
    )


def test_frontend_only_kinds_are_in_main_table_not_backend_only() -> None:
    """Backend-only kinds (today: ``conversation``) live in the
    sibling section. If a backend-only kind drifted into the main
    table without a frontend representation, downstream readers
    would be misled into thinking the cite button shows up for it.
    Cheap defensive check on the document's structure."""
    _require_docs_file()
    content = DOCS_PATH.read_text()
    # Split on the "Backend-only kinds" heading.
    parts = re.split(r"^##\s+Backend-only kinds\b", content, flags=re.MULTILINE)
    assert len(parts) == 2, (
        "docs/asset-kinds.md must have exactly one '## Backend-only kinds' "
        "section to separate frontend-rendered kinds from backend-only ones."
    )
    main_section, backend_only_section = parts
    main_kinds = set(_TABLE_KIND_ROW_RE.findall(main_section))
    backend_only_documented = set(_TABLE_KIND_ROW_RE.findall(backend_only_section))

    # Every BACKEND_ONLY_KINDS member must appear in the backend-only
    # section, not the main one.
    leaked = BACKEND_ONLY_KINDS & main_kinds
    assert not leaked, (
        f"Backend-only kind(s) {sorted(leaked)} are listed in the main "
        "kinds table; move them to the 'Backend-only kinds' section so "
        "readers don't expect frontend behavior for them."
    )
    missing_backend_only = BACKEND_ONLY_KINDS - backend_only_documented
    assert not missing_backend_only, (
        f"Backend-only kind(s) {sorted(missing_backend_only)} are "
        "registered in BACKEND_ONLY_KINDS but missing from the "
        "'Backend-only kinds' section of docs/asset-kinds.md."
    )
