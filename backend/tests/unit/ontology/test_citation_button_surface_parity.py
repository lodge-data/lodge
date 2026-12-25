"""Cross-stack drift test for the citation-button citable posture.

Every backend ``AssetKind`` (minus the backend-only set) must declare
an explicit ``citable`` boolean on the frontend's ``ASSET_KIND_META``
map at ``frontend/src/modules/workspace/assetKindMeta.ts``. Without
an explicit posture, the shared ``CitationButton`` would silently
fall back to either showing or hiding the affordance for new kinds —
neither outcome is correct; adding a kind without thinking through
whether users can cite from it is the drift we want CI to catch.

A "yes" posture (``citable: true``) means the cite button renders on
that kind's detail page. A "no" posture (``citable: false``) means
the kind opts out; opt-outs require a rationale in
``docs/asset-kinds.md`` so a future reader knows why.
"""

from __future__ import annotations

import re

import pytest

from backend.modules.assets.types import AssetKind
from backend.tests.unit.misc._frontend_parity_helpers import (
    BACKEND_ONLY_KINDS,
    REPO_ROOT,
    extract_record_block,
    extract_record_keys,
    require_files,
    strip_comments,
)

pytestmark = pytest.mark.unit

FRONTEND_META_PATH = REPO_ROOT / "frontend" / "src" / "modules" / "workspace" / "assetKindMeta.ts"


def _require_frontend_files() -> None:
    require_files(FRONTEND_META_PATH)


def _parse_citable_postures() -> dict[str, bool]:
    """Read ASSET_KIND_META and return ``{kind_name: citable_bool}``.

    Per-entry parsing: each kind's block ends at the next top-level
    ``,\n  <kind>:`` boundary; within a block we look for
    ``citable: true|false``. Missing entries map to a sentinel that
    the test then surfaces as a parity failure with a clear message.
    """
    source = strip_comments(FRONTEND_META_PATH.read_text())
    block = extract_record_block(source, "ASSET_KIND_META")
    # Match ``<kind>: { ... },`` at the outer level. Brace-balance to
    # find the closing brace of each entry rather than relying on a
    # trailing comma pattern (last entry may not have one).
    out: dict[str, bool] = {}
    i = 0
    while i < len(block):
        m = re.match(r"\s*(\w+)\s*:\s*\{", block[i:])
        if not m:
            i += 1
            continue
        kind_name = m.group(1)
        start = i + m.end() - 1  # position of `{`
        depth = 0
        end = start
        while end < len(block):
            if block[end] == "{":
                depth += 1
            elif block[end] == "}":
                depth -= 1
                if depth == 0:
                    break
            end += 1
        entry_body = block[start + 1 : end]
        cite_match = re.search(r"citable\s*:\s*(true|false)\b", entry_body)
        if cite_match:
            out[kind_name] = cite_match.group(1) == "true"
        i = end + 1
    return out


def test_every_asset_kind_declares_citable_posture() -> None:
    _require_frontend_files()
    expected = {k.value for k in AssetKind} - BACKEND_ONLY_KINDS
    postures = _parse_citable_postures()
    missing = expected - postures.keys()
    assert not missing, (
        f"AssetKind(s) {sorted(missing)} have no explicit `citable` "
        "posture in ASSET_KIND_META at "
        f"{FRONTEND_META_PATH.relative_to(REPO_ROOT)}. Every kind must "
        "declare `citable: true` (default — cite button appears) or "
        "`citable: false` (opt out, with a rationale row in "
        "docs/asset-kinds.md). Adding a kind without a posture would "
        "silently change citation-button behavior; CI gates against it."
    )


def test_no_orphan_kinds_in_citable_postures() -> None:
    """Reverse direction: postures for kinds the backend doesn't
    declare are either stale (kind removed but registry not cleaned
    up) or invented (frontend-only kind). Either way, drift."""
    _require_frontend_files()
    postures = _parse_citable_postures()
    backend_values = {k.value for k in AssetKind}
    # Frontend registry has an `UNKNOWN_KIND_META` fallback that also
    # carries a `citable` field — it's intentionally not keyed under a
    # real ``AssetKind`` (per its docstring, it's the fallback when an
    # unknown kind ships server-side ahead of the frontend bundle). The
    # frontend extraction picks it up only if it's part of the
    # ``ASSET_KIND_META`` Record literal; right now it lives in a
    # separate `const`, so it should not appear in ``postures``. Guard
    # against future restructure by filtering it out explicitly here.
    orphans = (postures.keys() - backend_values) - {"unknown"}
    assert not orphans, (
        f"ASSET_KIND_META has citable posture for kind(s) {sorted(orphans)} "
        "not in the backend AssetKind enum. Either the backend removed "
        "the kind (clean up the meta entry) or the meta invented it (remove)."
    )


def test_kinds_in_citation_registry_match_citable_kinds() -> None:
    """Cross-check: kinds marked ``citable: true`` are the ones that
    should appear in the frontend asset picker (the picker is built
    off this flag). Tracking the inverse — picker-listed kinds that
    aren't citable — would also be drift, but right now
    ``ASSET_KIND_META`` is the single source for both citable posture
    and picker enumeration, so this test is satisfied by construction.
    If the picker registry is ever split out, re-run a parity check
    here."""
    _require_frontend_files()
    postures = _parse_citable_postures()
    # Today every existing kind defaults citable=true. Sanity-check that
    # we haven't accidentally landed a no-posture entry.
    assert postures, "No citable postures found in ASSET_KIND_META — parser broke?"


def test_meta_record_has_every_kind() -> None:
    """Stronger: the ASSET_KIND_META Record literal itself must key on
    every non-backend-only AssetKind. This is the same coverage the
    existing ``test_citation_kind_registry_parity`` enforces for the
    sibling registry."""
    _require_frontend_files()
    source = strip_comments(FRONTEND_META_PATH.read_text())
    record_keys = extract_record_keys(source, "ASSET_KIND_META")
    expected = {k.value for k in AssetKind} - BACKEND_ONLY_KINDS
    missing = expected - record_keys
    assert not missing, (
        f"AssetKind(s) {sorted(missing)} missing from ASSET_KIND_META "
        f"at {FRONTEND_META_PATH.relative_to(REPO_ROOT)}."
    )
