"""Cross-stack drift test for workspace-hub wiring.

Every project-scoped backend ``AssetKind`` registered with ``is_workspace=True``
(via :mod:`backend.modules.assets.registry`) must appear as a value
in the ``HUB_KIND_TO_ASSET_KIND`` map at
``frontend/src/pages/WorkspaceHubPage.tsx``. That map bridges the
short ``HubKind`` route param (for example, ``"spreadsheet"``) back to
the full ``AssetKind`` (``"spreadsheet_workspace"``) the citation and lineage
routes expect. Without an entry, a workspace silently bypasses the
hub page — citations, snapshot history, linked-conversations panel,
and "Open in new chat" all stop working for that kind because the
polymorphic ``WorkspaceHubPage`` never receives the props it needs.
"""

from __future__ import annotations

import re

import pytest

from backend.modules.assets.registry import all_kinds
from backend.modules.assets.types import AssetKind
from backend.tests.unit.misc._frontend_parity_helpers import (
    REPO_ROOT,
    extract_record_block,
    require_files,
)

pytestmark = pytest.mark.unit

HUB_PAGE_PATH = REPO_ROOT / "frontend" / "src" / "pages" / "WorkspaceHubPage.tsx"


def _extract_hub_kind_to_asset_kind(source: str) -> dict[str, str]:
    """Return the ``HUB_KIND_TO_ASSET_KIND`` map as ``{hub: asset}``.

    The map's values are quoted AssetKind strings (not nested
    objects), so the shared ``extract_record_keys`` helper — which
    matches ``<key>: {`` — doesn't apply. The orphan + duplicate
    checks below need both sides of each entry, so this returns a
    dict rather than a set.
    """
    body = extract_record_block(source, "HUB_KIND_TO_ASSET_KIND")
    entries = re.findall(
        r"^\s*([a-z][a-z0-9_]*)\s*:\s*\"([^\"]+)\"\s*,?\s*$",
        body,
        re.MULTILINE,
    )
    if not entries:
        raise AssertionError(
            "Found zero entries inside HUB_KIND_TO_ASSET_KIND — the "
            "captured block is empty or the entry regex no longer "
            "matches. Update the parser before this test rots into a "
            "no-op."
        )
    return dict(entries)


def _backend_workspace_kinds() -> set[str]:
    """Physical workspaces with per-asset detail routes and metadata."""
    return {mod.kind.value for mod in all_kinds() if mod.is_workspace and mod.is_project_scoped}


def _backend_kind_values() -> set[str]:
    return {k.value for k in AssetKind}


def _require_frontend_files() -> None:
    require_files(HUB_PAGE_PATH)


def test_every_workspace_asset_kind_is_wired_through_the_hub() -> None:
    """Backend declares a project-scoped workspace → frontend MUST add a
    ``HUB_KIND_TO_ASSET_KIND`` entry. Without one, the workspace has
    no detail surface or routes through a non-hub page that lacks
    citations, snapshot history, and the linked-conversations panel.
    """
    _require_frontend_files()
    expected = _backend_workspace_kinds()
    mapping = _extract_hub_kind_to_asset_kind(HUB_PAGE_PATH.read_text())
    wired_asset_kinds = set(mapping.values())
    missing = expected - wired_asset_kinds
    assert not missing, (
        f"Workspace AssetKind(s) {sorted(missing)} are registered on the "
        f"backend as project-scoped workspaces "
        f"but missing from HUB_KIND_TO_ASSET_KIND at "
        f"{HUB_PAGE_PATH.relative_to(REPO_ROOT)}. Every workspace kind MUST "
        "route through WorkspaceHubPage so its citations, snapshot history, "
        "and linked-conversations panel are reachable. Add the entry plus "
        "an `export function <Kind>HubPage()` wrapper and a route in "
        "App.tsx - see spreadsheet for the canonical example."
    )


def test_no_orphan_hub_entries() -> None:
    """Every ``HUB_KIND_TO_ASSET_KIND`` value MUST map to a backend
    AssetKind with ``is_workspace=True``. Stale entries mean either
    the backend removed the workspace (frontend wasn't cleaned up)
    or someone wired the hub to a non-workspace kind (the hub page's
    stats and snapshot fetches 404 against endpoints that don't
    exist for that kind).
    """
    _require_frontend_files()
    mapping = _extract_hub_kind_to_asset_kind(HUB_PAGE_PATH.read_text())
    # The Data Map is a workspace of the project itself, not a separate asset in it.
    workspace_kinds = {mod.kind.value for mod in all_kinds() if mod.is_workspace}
    all_kind_values = _backend_kind_values()
    orphans_unknown = sorted(ak for ak in mapping.values() if ak not in all_kind_values)
    orphans_not_workspace = sorted(
        ak for ak in mapping.values() if ak in all_kind_values and ak not in workspace_kinds
    )
    assert not orphans_unknown, (
        f"HUB_KIND_TO_ASSET_KIND maps to AssetKind value(s) "
        f"{orphans_unknown} that are not in the backend AssetKind enum. "
        "The backend removed them — clean up the frontend entry."
    )
    assert not orphans_not_workspace, (
        f"HUB_KIND_TO_ASSET_KIND maps to AssetKind value(s) "
        f"{orphans_not_workspace} that exist on the backend but are NOT "
        "registered with is_workspace=True. The hub page's stats and "
        "snapshot fetches assume a workspace shape and will 404 against "
        "endpoints that don't exist for non-workspace kinds. Either flip "
        "is_workspace=True on the backend module if the kind really is a "
        "workspace, or remove the stale frontend entry."
    )


def test_every_hub_entry_has_a_distinct_workspace_target() -> None:
    """Two HubKinds mapping to the same AssetKind would mean one of
    them is a typo or a duplicate-via-rename that wasn't cleaned up.
    The hub page assumes a 1:1 mapping; ambiguity here makes
    reverse-lookup callers pick whichever key iteration happens to
    hit first — a silent correctness bug rather than a crash.
    """
    _require_frontend_files()
    mapping = _extract_hub_kind_to_asset_kind(HUB_PAGE_PATH.read_text())
    seen: dict[str, str] = {}
    duplicates: list[tuple[str, str, str]] = []
    for hub_kind, asset_kind in mapping.items():
        if asset_kind in seen:
            duplicates.append((asset_kind, seen[asset_kind], hub_kind))
        else:
            seen[asset_kind] = hub_kind
    assert not duplicates, (
        f"HUB_KIND_TO_ASSET_KIND has duplicate AssetKind targets: "
        f"{duplicates!r}. Each workspace AssetKind must be reached "
        "through exactly one HubKind."
    )
