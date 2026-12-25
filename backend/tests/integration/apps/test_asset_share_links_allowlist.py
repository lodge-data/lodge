"""Integration tests for share links."""

# ruff: noqa: F403,F405,I001

from __future__ import annotations

from backend.tests.integration.apps.asset_share_links_helpers import *  # noqa: F403


# ---------------------------------------------------------------------------
# SHAREABLE_KINDS allowlist invariant
# ---------------------------------------------------------------------------


class TestShareableKindsAllowlist:
    def test_shareable_kinds_are_explicit(self) -> None:
        # Regression: a future maintainer adding a kind to the
        # set must update + justify here. The current set ships only
        # the read-safe-with-recipient kinds.
        assert SHAREABLE_KINDS == frozenset(
            {"published_dataset", "document", "file", "datatable"}
        )
