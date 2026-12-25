"""Cross-stack drift test for the bundle-export serializer registry.

``backend/modules/lineage/bundle/serializers.py`` exposes a
``SERIALIZERS`` dict mapping every user-facing ``AssetKind`` to a
concrete content serializer. The drift gate enforces:

1. Every ``AssetKind`` (minus ``BACKEND_ONLY_KINDS``) has a registered
   serializer. There are no metadata-only opt-outs — the bundle's
   contract is "every reachable asset emits a real file."
2. No orphan entries in the registry (e.g. someone removed a kind
   from the enum but forgot to clean up the serializer).

The serializer functions themselves are exercised end-to-end by
``test_lineage_bundle_export.py``; this file's job is purely to
guard the registry's coverage at the framework boundary.
"""

from __future__ import annotations

import pytest

from backend.modules.assets.types import AssetKind
from backend.modules.lineage.bundle.serializers import SERIALIZERS
from backend.tests.unit.misc._frontend_parity_helpers import BACKEND_ONLY_KINDS

pytestmark = pytest.mark.unit


def test_every_asset_kind_has_a_serializer() -> None:
    """Coverage: each ``AssetKind`` value (minus the backend-only
    set) must appear as a key in ``SERIALIZERS``. Adding a new kind
    to the enum without registering a serializer would silently
    drop that kind from every bundle (no file emitted, manifest
    entry would carry an internal error). CI catches it here."""
    expected = {k for k in AssetKind if k.value not in BACKEND_ONLY_KINDS}
    missing = expected - SERIALIZERS.keys()
    assert not missing, (
        f"AssetKind(s) {sorted(k.value for k in missing)} have no "
        "registered bundle serializer. Add a "
        "``_serialize_<kind>`` function and an entry in "
        "``SERIALIZERS`` at "
        "backend/modules/lineage/bundle/serializers.py. The Phase 4 "
        "contract is that every reachable asset materializes real "
        "canonical content — no metadata-only opt-outs."
    )


def test_no_orphan_serializer_entries() -> None:
    """Reverse direction: a serializer registered for a kind not in
    the backend enum means either the enum dropped the kind (clean
    up the registry) or the registry invented a kind that doesn't
    exist. Either way, drift."""
    backend_values = {k for k in AssetKind}
    orphans = SERIALIZERS.keys() - backend_values
    assert not orphans, (
        f"SERIALIZERS has entries for kind(s) {sorted(k.value for k in orphans)} "
        "that are not in the backend AssetKind enum. Clean up the "
        "registry entry."
    )


def test_serializers_are_callable() -> None:
    """Sanity: every entry is callable. Catches obvious mistakes
    like registering a string or constant instead of a function."""
    for kind, serializer in SERIALIZERS.items():
        assert callable(serializer), f"SERIALIZERS[{kind.value!r}] is not callable: {serializer!r}"
