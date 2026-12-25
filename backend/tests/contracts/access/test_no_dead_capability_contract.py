"""A capability an operator can grant must be enforced somewhere. Ratchet.

This is the ``0058``/``0270`` guard. Migration ``0058`` created tenant-scoped
``role_templates(base_role, permissions JSONB)``; migration ``0270`` deleted it,
with this rationale: *"Role templates were never enforced by authorization.
Keeping them in the operator UI made them look like reusable access policies."*

A capability in the catalog that no code checks fails exactly that way. It shows
up in the role editor, an operator withholds it believing they have restricted
something, and nothing changes. That is worse than not offering it, because the
operator now believes a control exists.

The catalog is being built out alongside the gates that enforce it, so it cannot
be empty of unenforced names today. The baseline below records the ones still
waiting for their gate, and this contract fails if that list **grows** or if an
entry in it becomes stale. Shrinking it is the point; it must reach empty before
custom roles become grantable, because that is the moment an operator can first
compose a role out of these names.

``connector.read`` is why this exists: it sat in the catalog with no gate and
nothing noticed until it was looked for by hand.
"""

from __future__ import annotations

import functools
import re
from pathlib import Path

import pytest

from backend.core.authz.capabilities import KNOWN_CAPABILITIES, Capability
from backend.tests.contracts.access.production_sources import production_python_files

pytestmark = pytest.mark.contract

REPO_ROOT = Path(__file__).resolve().parents[4]
BASELINE_PATH = Path(__file__).parent / "unenforced_capability_baseline.txt"
CATALOG = REPO_ROOT / "backend" / "core" / "authz" / "capabilities.py"


@functools.cache
def _baseline() -> frozenset[str]:
    names: set[str] = set()
    for raw in BASELINE_PATH.read_text().splitlines():
        line = raw.strip()
        if line and not line.startswith("#"):
            names.add(line)
    return frozenset(names)


@functools.cache
def _enforced() -> frozenset[str]:
    """Capabilities some production module actually names.

    Both spellings count. A route gate passes the dotted string literal (an added
    ``Capability`` import in a route module would shift the ``line`` pin of every
    inventory entry below it), while the ontology policy engine and the built-in
    role composition use the enum attribute.

    The catalog itself is excluded, or every capability would trivially count as
    enforced by its own definition.
    """
    attribute_of = {member.value: member.name for member in Capability}
    found: set[str] = set()
    for path in production_python_files():
        if path.resolve() == CATALOG.resolve():
            continue
        source = path.read_text(encoding="utf-8")
        for capability in KNOWN_CAPABILITIES:
            if capability in found:
                continue
            if f'"{capability}"' in source or f"'{capability}'" in source:
                found.add(capability)
            elif re.search(rf"\bCapability\.{attribute_of[capability]}\b", source):
                found.add(capability)
    return frozenset(found)


def test_no_new_unenforced_capability() -> None:
    """Adding a capability means adding the gate that checks it, in the same change."""
    unenforced = frozenset(KNOWN_CAPABILITIES) - _enforced()
    appeared = sorted(unenforced - _baseline())
    assert not appeared, (
        "These capabilities are in the catalog but no production code checks them. "
        "A capability nobody enforces is a control an operator will believe in and "
        "not have; add the gate in the same change as the capability. If it is "
        "genuinely staged, add it to "
        f"{BASELINE_PATH.name} with the PR that will enforce it: {appeared}"
    )


def test_the_baseline_has_no_stale_entries() -> None:
    """A capability that gained a gate must leave the list, or the list stops biting.

    Without this the ratchet would let an enforced capability quietly lose its
    only gate again and still pass, since it would still be listed as expected.
    """
    unenforced = frozenset(KNOWN_CAPABILITIES) - _enforced()
    now_enforced = sorted(_baseline() - unenforced)
    assert not now_enforced, (
        f"These capabilities are enforced now; remove them from {BASELINE_PATH.name} "
        f"to lock the progress in: {now_enforced}"
    )


def test_the_baseline_only_names_real_capabilities() -> None:
    """A typo here would silently excuse a genuinely dead capability."""
    unknown = sorted(_baseline() - frozenset(KNOWN_CAPABILITIES))
    assert not unknown, (
        f"{BASELINE_PATH.name} names capabilities that are not in the catalog. "
        f"Remove them, or fix the spelling: {unknown}"
    )
