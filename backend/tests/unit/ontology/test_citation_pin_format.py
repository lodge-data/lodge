"""Unit tests for the pinned-version citation suffix.

Pure tests — no DB. Verifies each formatter's behavior when
``FormatContext.pinned_version`` is set, and that the absence of
a pin leaves the unpinned output byte-identical (backward compat
for pre-pin publications).
"""

from __future__ import annotations

from datetime import date

import pytest

from backend.models.publishing import CitationCreator, CitationMetadata
from backend.modules.publishing.formats import (
    FormatContext,
    PinnedVersion,
    format_apa,
    format_bibtex,
    format_chicago,
    format_ris,
)

pytestmark = pytest.mark.unit


@pytest.fixture
def meta() -> CitationMetadata:
    return CitationMetadata(
        title="Snapshot of Operational Evidence",
        creators=[CitationCreator(name="Jane Doe")],
        publication_year=2026,
        publisher="Lodge",
        resource_type="Dataset",
    )


@pytest.fixture
def pin() -> PinnedVersion:
    return PinnedVersion(version_number=3, captured_at=date(2026, 4, 19))


class TestApaPinSuffix:
    def test_without_pin_unchanged(self, meta: CitationMetadata) -> None:
        ctx = FormatContext(default_title="X")
        out = format_apa(meta, ctx)
        assert "Version" not in out
        assert "retrieved" not in out

    def test_with_pin_suffix_appended(self, meta: CitationMetadata, pin: PinnedVersion) -> None:
        ctx = FormatContext(default_title="X", pinned_version=pin)
        out = format_apa(meta, ctx)
        assert out.endswith("[Version 3, retrieved 2026-04-19]")


class TestChicagoPinSuffix:
    def test_with_pin(self, meta: CitationMetadata, pin: PinnedVersion) -> None:
        ctx = FormatContext(default_title="X", pinned_version=pin)
        out = format_chicago(meta, ctx)
        assert "[Version 3, retrieved 2026-04-19]" in out


class TestBibtexPinField:
    def test_without_pin_has_no_note_field(self, meta: CitationMetadata) -> None:
        ctx = FormatContext(default_title="X")
        out = format_bibtex(meta, ctx)
        assert "note = " not in out

    def test_with_pin_emits_note_field(self, meta: CitationMetadata, pin: PinnedVersion) -> None:
        ctx = FormatContext(default_title="X", pinned_version=pin)
        out = format_bibtex(meta, ctx)
        assert "note = {Version 3, retrieved 2026-04-19}" in out


class TestRisPinField:
    def test_with_pin_emits_m1(self, meta: CitationMetadata, pin: PinnedVersion) -> None:
        ctx = FormatContext(default_title="X", pinned_version=pin)
        out = format_ris(meta, ctx)
        assert "M1  - Version 3, retrieved 2026-04-19" in out

    def test_without_pin_no_m1(self, meta: CitationMetadata) -> None:
        ctx = FormatContext(default_title="X")
        out = format_ris(meta, ctx)
        assert "M1  - " not in out


class TestPinImmutability:
    def test_pin_frozen_dataclass(self, pin: PinnedVersion) -> None:
        with pytest.raises(Exception):
            pin.version_number = 99  # type: ignore[misc]

    def test_format_context_frozen(self) -> None:
        ctx = FormatContext(default_title="X")
        with pytest.raises(Exception):
            ctx.default_title = "Y"  # type: ignore[misc]
