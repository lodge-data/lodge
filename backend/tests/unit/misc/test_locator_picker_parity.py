"""Cross-stack drift test for pick-mode coverage.

The pick-mode infrastructure (``usePickMode`` hook + URL grammar) lets
a user click a specific paragraph / cell / segment / row / feature /
node etc. as the structured location for a manual citation. Per-kind
detail pages opt into pick mode via the ``pickMode`` posture on
``AssetKindFrontendMeta``.

Symmetry rule: every kind that has matching ``LOCATOR_BUILDERS`` and
``LOCATOR_PARSERS`` entries (meaning the URL grammar can *build and
parse* a structured locator for this kind) must also declare a
non-``"none"`` ``pickMode`` posture in ``assetKindMeta.ts``.
Otherwise, the citer's "Add location" button would navigate the user
to a destination page that has no way to *produce* a locator —
they'd land in pick mode with no affordance to complete it.

The gate accepts ``"registered"`` (per-kind detail page handles pick
mode today) or ``"deferred"`` (declared as intentionally-pending;
lights up later). It rejects ``"none"`` for any kind with a locator
handler.

Reverse direction: kinds with ``pickMode: "registered" | "deferred"``
must have either dedicated builders and parsers or a generic locator
contract — otherwise pick mode has no locator grammar to use.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from backend.modules.assets.types import AssetKind
from backend.tests.unit.misc._frontend_parity_helpers import (
    BACKEND_ONLY_KINDS,
    REPO_ROOT,
    extract_record_block,
    require_files,
    strip_comments,
)

pytestmark = pytest.mark.unit

FRONTEND_META_PATH = REPO_ROOT / "frontend" / "src" / "modules" / "workspace" / "assetKindMeta.ts"
FRONTEND_LOCATOR_PATH = (
    REPO_ROOT / "frontend" / "src" / "modules" / "workspace" / "assetKindLocator.ts"
)
FRONTEND_LOCATOR_BUILD_PATH = FRONTEND_LOCATOR_PATH.with_name("assetKindLocatorBuild.ts")


def _require_frontend_files() -> None:
    require_files(FRONTEND_META_PATH, FRONTEND_LOCATOR_PATH, FRONTEND_LOCATOR_BUILD_PATH)


def _parse_pick_modes() -> dict[str, str]:
    """Read ASSET_KIND_META and return ``{kind: pickMode_value}``."""
    source = strip_comments(FRONTEND_META_PATH.read_text())
    block = extract_record_block(source, "ASSET_KIND_META")
    out: dict[str, str] = {}
    i = 0
    while i < len(block):
        m = re.match(r"\s*(\w+)\s*:\s*\{", block[i:])
        if not m:
            i += 1
            continue
        kind_name = m.group(1)
        start = i + m.end() - 1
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
        pm_match = re.search(r'pickMode\s*:\s*"(registered|deferred|none)"', entry_body)
        if pm_match:
            out[kind_name] = pm_match.group(1)
        i = end + 1
    return out


def _parse_locator_handler_kinds() -> set[str]:
    """Dedicated locator kinds must have both a builder and a parser."""
    builders = _parse_locator_kinds(FRONTEND_LOCATOR_BUILD_PATH, "LOCATOR_BUILDERS")
    parsers = _parse_locator_kinds(FRONTEND_LOCATOR_PATH, "LOCATOR_PARSERS")
    assert builders == parsers, "dedicated locator builders and parsers must match"
    return builders


def _parse_locator_kinds(path: Path, declaration: str) -> set[str]:
    block = extract_record_block(strip_comments(path.read_text()), declaration)
    return set(re.findall(r"^\s*(\w+)\s*:", block, flags=re.MULTILINE))


def test_every_kind_declares_pick_mode_posture() -> None:
    _require_frontend_files()
    expected = {k.value for k in AssetKind} - BACKEND_ONLY_KINDS
    postures = _parse_pick_modes()
    missing = expected - postures.keys()
    assert not missing, (
        f"AssetKind(s) {sorted(missing)} have no explicit `pickMode` "
        "posture in ASSET_KIND_META at "
        f"{FRONTEND_META_PATH.relative_to(REPO_ROOT)}. Every kind "
        'must declare `pickMode: "registered" | "deferred" | '
        '"none"`. Adding a kind without a posture would silently '
        "skip the pick-mode parity check below."
    )


def test_locator_handler_kinds_have_non_none_pick_mode() -> None:
    """Symmetry: kinds that can deep-link *in* (have a
    dedicated locator builder and parser entries)
    must also support being picked *as* a citation target. Otherwise
    the citer's "Add location" button would route the user to a
    destination page that has no way to produce a structured
    locator."""
    _require_frontend_files()
    locator_kinds = _parse_locator_handler_kinds()
    postures = _parse_pick_modes()
    violators = sorted(k for k in locator_kinds if postures.get(k, "none") == "none")
    assert not violators, (
        f"AssetKind(s) {violators} have dedicated locator builders and parsers "
        '(Phase 3 deep-link grammar) but `pickMode: "none"` in '
        "ASSET_KIND_META. Either light up a destination-side picker "
        '(set `pickMode: "registered"`), mark it pending '
        '(`pickMode: "deferred"`), or remove the dedicated locator '
        "entries. Mismatched postures break the cite-button's "
        '"Add location" affordance — it offers picking but the '
        "destination page has no way to complete it."
    )


def test_pick_mode_kinds_have_locator_handler() -> None:
    """Reverse: a kind that opts into ``pickMode: "registered"`` or
    ``"deferred"`` must have a dedicated or generic locator contract — pick mode has no
    URL grammar to roundtrip a locator without one."""
    _require_frontend_files()
    locator_kinds = _parse_locator_handler_kinds() | _parse_locator_kinds(
        FRONTEND_LOCATOR_BUILD_PATH, "LOCATOR_CONTRACT_KEYS"
    )
    postures = _parse_pick_modes()
    violators = sorted(
        k for k, v in postures.items() if v in ("registered", "deferred") and k not in locator_kinds
    )
    assert not violators, (
        f"AssetKind(s) {violators} declare a non-`none` pickMode "
        "but have no dedicated or generic locator contract. "
        "Add a handler (build + parse) before opting into pick mode."
    )


def _parse_pick_paths() -> set[str]:
    """Return the set of kinds that declare a ``pickPath:`` field on
    their entry in ``ASSET_KIND_META``.

    ``pickPath`` is the override that routes pick mode to the actual
    workspace surface (where the user can click) instead of falling
    back to the hub/info ``detailPath``. Used by the gate below to
    enforce that every locator-bearing kind opts in explicitly.
    """
    source = strip_comments(FRONTEND_META_PATH.read_text())
    block = extract_record_block(source, "ASSET_KIND_META")
    out: set[str] = set()
    i = 0
    while i < len(block):
        m = re.match(r"\s*(\w+)\s*:\s*\{", block[i:])
        if not m:
            i += 1
            continue
        kind_name = m.group(1)
        start = i + m.end() - 1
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
        if re.search(r"\bpickPath\s*:", entry_body):
            out.add(kind_name)
        i = end + 1
    return out


def _parse_location_paths() -> set[str]:
    """Return the set of kinds that declare ``locationPath:`` in
    ``ASSET_KIND_META``.

    ``locationPath`` is the open-time sibling of ``pickPath``: it
    routes citation hover/context "Open" actions to the actual
    content surface and appends the locator suffix so the destination
    can highlight the cited paragraph/cell/node/feature.
    """
    source = strip_comments(FRONTEND_META_PATH.read_text())
    block = extract_record_block(source, "ASSET_KIND_META")
    out: set[str] = set()
    i = 0
    while i < len(block):
        m = re.match(r"\s*(\w+)\s*:\s*\{", block[i:])
        if not m:
            i += 1
            continue
        kind_name = m.group(1)
        start = i + m.end() - 1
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
        if re.search(r"\blocationPath\s*:", entry_body):
            out.add(kind_name)
        i = end + 1
    return out


def test_locator_bearing_kinds_declare_pick_path() -> None:
    """Drift gate: every kind with ``pickMode: "registered" | "deferred"``
    MUST declare a ``pickPath`` field on its ``ASSET_KIND_META`` entry.

    Without ``pickPath``, the citer's "Add location" button falls
    back to ``detailPath`` — for most workspaces that's a hub/info
    page that has *no clickable content surface*. The user lands in
    pick mode with nowhere to click. This was the original UX flaw
    (banner asks the user to type an A1 address) that triggered the
    rewrite.

    ``pickPath`` MAY equal ``detailPath`` (the ``document`` kind is
    legitimately like this — its info page already renders clickable
    paragraphs). What's not OK is silently inheriting the hub-style
    detail path. Declaring ``pickPath`` explicitly forces a
    per-kind decision and surfaces drift in code review.
    """
    _require_frontend_files()
    postures = _parse_pick_modes()
    pick_paths = _parse_pick_paths()
    locator_bearing = {k for k, v in postures.items() if v in ("registered", "deferred")}
    missing = sorted(locator_bearing - pick_paths)
    assert not missing, (
        f"AssetKind(s) {missing} declare a non-`none` `pickMode` but "
        "have no `pickPath:` field on their `ASSET_KIND_META` entry. "
        "Pick mode would route the user to the kind's `detailPath` "
        "(typically a hub/info page with no clickable content) and "
        "they'd be stranded. Declare `pickPath` -- it may equal "
        "`detailPath` if the detail page IS the picking surface "
        "(see `document`), but the field MUST be present so the "
        "destination is reviewable in code review."
    )


def test_non_pickable_kinds_do_not_declare_pick_path() -> None:
    """Symmetry: a kind with ``pickMode: "none"`` MUST NOT declare a
    ``pickPath``. That would be dead code (the citer's "Add
    location" button is gated on ``pickMode !== "none"``) and a
    sign that the contributor's intent disagreed with the posture.
    """
    _require_frontend_files()
    postures = _parse_pick_modes()
    pick_paths = _parse_pick_paths()
    violators = sorted(k for k, v in postures.items() if v == "none" and k in pick_paths)
    assert not violators, (
        f'AssetKind(s) {violators} declare `pickMode: "none"` but '
        "also have a `pickPath:` field. Either remove the field (the "
        'kind isn\'t pickable) or flip the posture to `"registered"` '
        'or `"deferred"`. Dead pickPath fields make the parity '
        "story confusing and rot into 'why is this here?' questions "
        "during the next reviewer's spot-check."
    )


def test_locator_bearing_kinds_declare_location_path() -> None:
    """Every kind with a locator grammar must explicitly say where
    citation Open actions should land.

    ``detailPath`` is often a hub/info page. That is fine for browsing
    an asset, but wrong for "open this citation" because the user
    expects the real workspace/read surface to open and highlight the
    locator. ``locationPath`` may equal ``detailPath`` for kinds whose
    detail surface is the content surface (document), but it must be
    explicit so review catches hub regressions.
    """
    _require_frontend_files()
    locator_kinds = _parse_locator_handler_kinds()
    location_paths = _parse_location_paths()
    missing = sorted(locator_kinds - location_paths)
    assert not missing, (
        f"AssetKind(s) {missing} have dedicated locator grammar but "
        "no `locationPath:` in ASSET_KIND_META. Citation hover/context "
        "Open actions would fall back to `detailPath`, which is often "
        "an info page that cannot highlight the cited location."
    )
