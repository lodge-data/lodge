"""Pin the publish/share/embed capability matrix per :class:`AssetKind`.

The product exposes ten asset kinds, but only some support publishing,
share-link issuance, or embed-token issuance. Enumeration of which is
spread across three modules:

- :mod:`backend.core.publishing.base` (``_registry`` of ``PublishAdapter``)
- :mod:`backend.modules.share_links.service` (``SHAREABLE_KINDS``)
- :mod:`backend.modules.embeds.service` (``EMBEDDABLE_KINDS``)

These tests treat the union as a single audit surface. Adding a new
:class:`AssetKind` without consciously deciding its three capabilities
fails this test. Likewise, adding a publish adapter, widening
``SHAREABLE_KINDS``, or widening ``EMBEDDABLE_KINDS`` must come with an
update here so the change is visible in code review.

Without this test, a future maintainer who adds (say) a "Network can
be shared" path silently widens the data-egress surface without
review. The matrix forces the conversation onto the diff.
"""

from __future__ import annotations

import pytest

from backend.core.publishing.base import (
    UnknownSourceTypeError,
    get_adapter,
    registered_source_types,
)
from backend.modules.assets.types import AssetKind
from backend.modules.embeds.service import EMBEDDABLE_KINDS
from backend.modules.share_links.service import SHAREABLE_KINDS

pytestmark = pytest.mark.unit


# ---------------------------------------------------------------------------
# Source-type ↔ AssetKind mapping for publication registry.
#
# The publish registry is keyed by ``source_type`` (the column on
# ``PublishedDataset``), not by ``AssetKind``. ``"network"`` covers
# both NETWORK_MAPPING and NETWORK_WORKSPACE — that polymorphism is a
# product invariant and is exercised in
# :func:`test_network_source_type_covers_both_kinds` so no future
# refactor accidentally collapses it.
# ---------------------------------------------------------------------------

_SOURCE_TYPE_TO_KINDS: dict[str, frozenset[AssetKind]] = {
    "document_workspace": frozenset({AssetKind.DOCUMENT_WORKSPACE}),
    "network": frozenset({AssetKind.NETWORK_MAPPING, AssetKind.NETWORK_WORKSPACE}),
    "spreadsheet": frozenset({AssetKind.SPREADSHEET_WORKSPACE}),
    "transform": frozenset({AssetKind.TRANSFORM}),
}


def _publishable_kinds() -> frozenset[AssetKind]:
    """Resolve the registered ``source_type`` keys into ``AssetKind``s.

    Uses the public :func:`registered_source_types` to avoid coupling
    the audit to the registry's internal storage shape.
    """
    registered = registered_source_types()
    unmapped = registered - _SOURCE_TYPE_TO_KINDS.keys()
    if unmapped:
        pytest.fail(
            f"publish source_type(s) {sorted(unmapped)!r} have no AssetKind mapping "
            f"in this audit; add an entry to _SOURCE_TYPE_TO_KINDS or unregister the adapter"
        )
    kinds: set[AssetKind] = set()
    for source_type in registered:
        kinds |= _SOURCE_TYPE_TO_KINDS[source_type]
    return frozenset(kinds)


# ---------------------------------------------------------------------------
# Canonical capability matrix.
#
# Every member of :class:`AssetKind` MUST appear here. Adding a new
# enum value triggers ``test_every_asset_kind_classified`` until a row
# is added below. Each row is a tuple of (publishable, shareable,
# embeddable) — read as a pinned policy decision, not a derived fact.
# ---------------------------------------------------------------------------

_EXPECTED_MATRIX: dict[AssetKind, tuple[bool, bool, bool]] = {
    # raw-data primitives — currently neither publishable nor embeddable;
    # share is gated by per-recipient password (by design).
    AssetKind.ENTITY: (False, False, False),
    AssetKind.RELATIONSHIP: (False, False, False),
    AssetKind.CONNECTOR: (False, False, False),
    AssetKind.DATATABLE: (False, True, False),
    AssetKind.DOCUMENT: (False, True, False),
    AssetKind.FILE: (False, True, False),
    # Video preserves File as the byte authority. External sharing continues
    # through that governed source until a dedicated video share surface exists.
    AssetKind.VIDEO: (False, False, False),
    AssetKind.WEB_CORPUS: (False, False, False),
    AssetKind.TABULAR_ONTOLOGY_MAPPING: (False, False, False),
    AssetKind.NETWORK_GRAPH_PROJECTION: (False, False, False),
    # collaborative workspaces — publishable via dedicated adapters.
    AssetKind.DOCUMENT_WORKSPACE: (True, False, False),
    AssetKind.NETWORK_MAPPING: (True, False, False),
    AssetKind.NETWORK_WORKSPACE: (True, False, False),
    AssetKind.SPREADSHEET_WORKSPACE: (True, False, False),
    AssetKind.VIDEO_WORKSPACE: (False, False, False),
    AssetKind.ONTOLOGY_WORKSPACE: (False, False, False),
    AssetKind.APP_WORKSPACE: (False, False, False),
    AssetKind.CONVERSATION: (False, False, False),
    AssetKind.ONTOLOGY_OPERATION: (False, False, False),
    # Models are governed operational assets. Releases and deployments have
    # dedicated lifecycle APIs; the generic publish/share/embed surfaces must
    # not bypass those controls.
    AssetKind.MODEL: (False, False, False),
    AssetKind.MODEL_STUDIO: (False, False, False),
    AssetKind.ONTOLOGY_STUDIO: (False, False, False),
    # publication is the ONLY kind currently wired for embeds — embeds
    # serve published artifacts to external sites and cannot be issued
    # against live workspaces.
    AssetKind.PUBLISHED_DATASET: (False, True, True),
    # transforms publish via TransformPublishAdapter — the
    # publication freezes the recipe + run/version provenance for
    # citation. No share/embed surface yet.
    AssetKind.TRANSFORM: (True, False, False),
    # automations are editable workspace assets, but not directly
    # publishable/shareable/embeddable as raw external artifacts.
    AssetKind.WORKFLOW_AUTOMATION: (False, False, False),
}


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


def test_every_asset_kind_classified() -> None:
    """A new member of :class:`AssetKind` must come with an entry in
    :data:`_EXPECTED_MATRIX`. Without this gate, a new kind silently
    inherits ``(False, False, False)`` and we lose the audit signal."""
    declared = set(AssetKind)
    classified = set(_EXPECTED_MATRIX)
    missing = declared - classified
    extra = classified - declared
    assert not missing, (
        f"AssetKind(s) without a capability matrix entry: {sorted(k.value for k in missing)}. "
        f"Add a row to _EXPECTED_MATRIX with (publishable, shareable, embeddable)."
    )
    assert not extra, (
        f"capability matrix references unknown AssetKind(s): {sorted(k.value for k in extra)}. "
        f"Remove the stale row(s)."
    )


def test_publish_registry_matches_matrix() -> None:
    """The set of kinds reachable through registered ``PublishAdapter``s
    must equal the set marked publishable in :data:`_EXPECTED_MATRIX`.
    Asymmetry means either an adapter was added without justifying
    here, or a kind was marked publishable without a matching adapter
    — both leak into runtime as 404 / 500."""
    actual = _publishable_kinds()
    expected = frozenset(k for k, (pub, _, _) in _EXPECTED_MATRIX.items() if pub)
    assert actual == expected, (
        f"publish adapters cover {sorted(k.value for k in actual)}, "
        f"matrix expects {sorted(k.value for k in expected)}"
    )


def test_share_kinds_match_matrix() -> None:
    actual = frozenset({AssetKind(value) for value in SHAREABLE_KINDS})
    expected = frozenset(k for k, (_, share, _) in _EXPECTED_MATRIX.items() if share)
    assert actual == expected, (
        f"SHAREABLE_KINDS = {sorted(k.value for k in actual)}, "
        f"matrix expects {sorted(k.value for k in expected)}"
    )


def test_embed_kinds_match_matrix() -> None:
    actual = frozenset({AssetKind(value) for value in EMBEDDABLE_KINDS})
    expected = frozenset(k for k, (_, _, embed) in _EXPECTED_MATRIX.items() if embed)
    assert actual == expected, (
        f"EMBEDDABLE_KINDS = {sorted(k.value for k in actual)}, "
        f"matrix expects {sorted(k.value for k in expected)}"
    )


def test_share_kinds_are_canonical_strings() -> None:
    """Each shareable string MUST round-trip through :class:`AssetKind`.
    A typo (e.g. ``"datatables"``) would silently never match incoming
    requests; the test catches stringly-typed regressions."""
    for value in SHAREABLE_KINDS:
        AssetKind(value)  # raises ValueError if unknown


def test_embed_kinds_are_canonical_strings() -> None:
    for value in EMBEDDABLE_KINDS:
        AssetKind(value)


def test_network_source_type_covers_both_kinds() -> None:
    """``"network"`` is the only polymorphic publish source — it
    accepts both :data:`AssetKind.NETWORK_MAPPING` and
    :data:`AssetKind.NETWORK_WORKSPACE`. Lock the polymorphism in so a
    future split into two adapters (or a collapse to one kind) shows
    up in code review."""
    assert _SOURCE_TYPE_TO_KINDS["network"] == frozenset(
        {AssetKind.NETWORK_MAPPING, AssetKind.NETWORK_WORKSPACE}
    )


def test_published_dataset_is_terminal_not_publishable() -> None:
    """A publication is the OUTPUT of publishing, not a source. If a
    future change ever wires :data:`AssetKind.PUBLISHED_DATASET` as a
    publish source, the recursion would be silent — pin the invariant
    here."""
    assert _EXPECTED_MATRIX[AssetKind.PUBLISHED_DATASET][0] is False
    with pytest.raises(UnknownSourceTypeError):
        get_adapter("published_dataset")
