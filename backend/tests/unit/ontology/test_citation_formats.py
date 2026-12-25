"""Tests for the APA / BibTeX / RIS / Chicago citation formatters."""

from __future__ import annotations

import pytest

from backend.models.publishing import (
    CitationCreator,
    CitationMetadata,
)
from backend.modules.publishing import (
    FormatContext,
    format_apa,
    format_bibtex,
    format_chicago,
    format_ris,
)

pytestmark = pytest.mark.unit


def _ctx(**kwargs) -> FormatContext:
    return FormatContext(
        default_title=kwargs.pop("default_title", "A Default Title"),
        default_publisher=kwargs.pop("default_publisher", "Lodge"),
        default_year=kwargs.pop("default_year", 2026),
        default_url=kwargs.pop("default_url", None),
    )


class TestAPA:
    def test_single_author(self) -> None:
        meta = CitationMetadata(
            creators=[CitationCreator(name="Jane Marie Doe")],
            title="On the Nature of Things",
            publisher="Acme Press",
            publication_year=2025,
        )
        result = format_apa(meta, _ctx())
        assert result == "Doe, J. M. (2025). On the Nature of Things. Acme Press."

    def test_two_authors_uses_ampersand(self) -> None:
        meta = CitationMetadata(
            creators=[
                CitationCreator(name="Jane Doe"),
                CitationCreator(name="Alice Smith"),
            ],
            title="Joint Work",
            publication_year=2026,
        )
        # APA 7: two authors = ``A, & B`` (Oxford-comma + ampersand).
        assert "Doe, J., & Smith, A." in format_apa(meta, _ctx())

    def test_three_authors(self) -> None:
        meta = CitationMetadata(
            creators=[
                CitationCreator(name="A A"),
                CitationCreator(name="B B"),
                CitationCreator(name="C C"),
            ],
            title="T",
            publication_year=2026,
        )
        assert "A, A., B, B., & C, C." in format_apa(meta, _ctx())

    def test_over_20_authors_uses_ellipsis(self) -> None:
        # APA 7 §9.8 specifies U+2026 for the ellipsis. ASCII
        # "..." is tolerated by most CSL engines but fails strict
        # institutional validators.
        creators = [CitationCreator(name=f"First{i} Last{i}") for i in range(21)]
        meta = CitationMetadata(creators=creators, title="T", publication_year=2026)
        result = format_apa(meta, _ctx())
        assert "\u2026" in result
        # First 19 inverted → "Last0, F., ... Last18, F."; ellipsis
        # follows; then the final author "Last20, F." closes it.
        assert "Last20, F." in result
        assert "Last19" not in result  # middle author dropped

    def test_falls_back_to_default_title_when_unset(self) -> None:
        meta = CitationMetadata(
            creators=[CitationCreator(name="Jane Doe")],
            publication_year=2026,
        )
        assert "A Default Title" in format_apa(meta, _ctx())

    def test_falls_back_to_default_year_when_unset(self) -> None:
        meta = CitationMetadata(
            creators=[CitationCreator(name="Jane Doe")],
            title="T",
        )
        assert "(2026)" in format_apa(meta, _ctx())

    def test_anonymous_when_no_creators(self) -> None:
        meta = CitationMetadata(title="Orphan", publication_year=2026)
        assert format_apa(meta, _ctx()).startswith("Anonymous")

    def test_doi_appended(self) -> None:
        meta = CitationMetadata(
            creators=[CitationCreator(name="Jane Doe")],
            title="T",
            publication_year=2026,
            doi="10.1234/abcd",
        )
        result = format_apa(meta, _ctx())
        assert result.endswith("https://doi.org/10.1234/abcd")

    def test_url_appended_when_no_doi(self) -> None:
        meta = CitationMetadata(
            creators=[CitationCreator(name="Jane Doe")],
            title="T",
            publication_year=2026,
        )
        result = format_apa(meta, _ctx(default_url="https://x.example.com/p/1"))
        assert result.endswith("https://x.example.com/p/1")

    def test_mononym_not_inverted(self) -> None:
        meta = CitationMetadata(
            creators=[CitationCreator(name="Cher")],
            title="T",
            publication_year=2026,
        )
        assert "Cher (2026)" in format_apa(meta, _ctx())


class TestChicago:
    def test_first_author_inverted_only(self) -> None:
        meta = CitationMetadata(
            creators=[
                CitationCreator(name="Jane Marie Doe"),
                CitationCreator(name="Alice Smith"),
            ],
            title="Joint Work",
            publication_year=2026,
        )
        result = format_chicago(meta, _ctx())
        # Chicago inverts first author only; subsequent authors
        # stay in natural order.
        assert "Doe, Jane Marie" in result
        assert "Alice Smith" in result
        assert ", and " in result

    def test_three_authors_oxford_comma(self) -> None:
        meta = CitationMetadata(
            creators=[
                CitationCreator(name="A A"),
                CitationCreator(name="B B"),
                CitationCreator(name="C C"),
            ],
            title="T",
            publication_year=2026,
        )
        # Chicago: ``A, A., B B, and C C``.
        assert ", and C C" in format_chicago(meta, _ctx())

    def test_title_in_curly_quotes(self) -> None:
        meta = CitationMetadata(
            creators=[CitationCreator(name="Jane Doe")],
            title="On Things",
            publication_year=2026,
        )
        assert "\u201cOn Things.\u201d" in format_chicago(meta, _ctx())


class TestBibtex:
    def test_emits_misc_by_default(self) -> None:
        meta = CitationMetadata(
            creators=[CitationCreator(name="Jane Doe")],
            title="T",
            publication_year=2026,
        )
        assert format_bibtex(meta, _ctx()).startswith("@misc{")

    def test_resource_type_maps_to_entry_type(self) -> None:
        meta = CitationMetadata(
            creators=[CitationCreator(name="Jane Doe")],
            title="T",
            publication_year=2026,
            resource_type="Report",
        )
        assert format_bibtex(meta, _ctx()).startswith("@techreport{")

    def test_citekey_pattern(self) -> None:
        meta = CitationMetadata(
            creators=[CitationCreator(name="Jane Marie Doe")],
            title="Three Word Title Here",
            publication_year=2026,
        )
        out = format_bibtex(meta, _ctx())
        # Last name + year + first 3 title words CamelCased.
        assert "@misc{Doe2026ThreeWordTitle," in out

    def test_citekey_cjk_author_uses_hex_fallback(self) -> None:
        # CJK last names get stripped to empty by the
        # ASCII-alphanumeric scrub. The regression guard: a hex
        # fallback keeps keys unique across same-year-similar-
        # title CJK-authored papers instead of collapsing them
        # all to year + title.
        meta_a = CitationMetadata(
            creators=[CitationCreator(name="太郎 田中")],
            title="Study",
            publication_year=2026,
        )
        meta_b = CitationMetadata(
            creators=[CitationCreator(name="花子 山本")],
            title="Study",
            publication_year=2026,
        )
        key_a = format_bibtex(meta_a, _ctx()).splitlines()[0]
        key_b = format_bibtex(meta_b, _ctx()).splitlines()[0]
        assert key_a != key_b  # no collision
        # Neither key collapses to just "2026Study".
        assert "@misc{2026Study," not in key_a
        assert "@misc{2026Study," not in key_b

    def test_bibtex_escapes_special_chars(self) -> None:
        meta = CitationMetadata(
            creators=[CitationCreator(name="Jane Doe")],
            title="Tags & Tokens #1",
            publication_year=2026,
        )
        out = format_bibtex(meta, _ctx())
        # & → \&, # → \#
        assert "\\&" in out
        assert "\\#" in out
        # Raw unescaped chars absent from title field line.
        title_line = next(ln for ln in out.splitlines() if "title = " in ln)
        assert "& " not in title_line.replace("\\&", "")

    def test_authors_joined_with_bibtex_and(self) -> None:
        meta = CitationMetadata(
            creators=[
                CitationCreator(name="Jane Doe"),
                CitationCreator(name="Alice Smith"),
            ],
            title="T",
            publication_year=2026,
        )
        assert "Jane Doe and Alice Smith" in format_bibtex(meta, _ctx())

    def test_no_authors_omits_author_field(self) -> None:
        meta = CitationMetadata(title="T", publication_year=2026)
        out = format_bibtex(meta, _ctx())
        assert "author = " not in out
        assert "title = {T}" in out

    def test_doi_and_url_exclusive(self) -> None:
        # When DOI is present, URL isn't redundantly added.
        meta = CitationMetadata(
            creators=[CitationCreator(name="X Y")],
            title="T",
            publication_year=2026,
            doi="10.1234/abcd",
        )
        out = format_bibtex(meta, _ctx(default_url="https://x.example.com/p/1"))
        assert "doi = {10.1234/abcd}" in out
        assert "url = " not in out


class TestRis:
    def test_starts_with_ty_and_ends_with_er(self) -> None:
        meta = CitationMetadata(
            creators=[CitationCreator(name="Jane Doe")],
            title="T",
            publication_year=2026,
        )
        out = format_ris(meta, _ctx())
        lines = out.splitlines()
        assert lines[0].startswith("TY  - ")
        assert lines[-1] == "ER  - "

    def test_type_code_mapping(self) -> None:
        meta = CitationMetadata(
            creators=[CitationCreator(name="X")],
            title="T",
            publication_year=2026,
            resource_type="Dataset",
        )
        assert format_ris(meta, _ctx()).splitlines()[0] == "TY  - DATA"

    def test_newlines_in_abstract_flattened(self) -> None:
        # RIS values are single-line; literal newlines would
        # break the parser.
        meta = CitationMetadata(
            creators=[CitationCreator(name="X")],
            title="T",
            publication_year=2026,
            abstract="Line 1\nLine 2\r\nLine 3",
        )
        out = format_ris(meta, _ctx())
        ab_line = next(ln for ln in out.splitlines() if ln.startswith("AB  - "))
        assert "\n" not in ab_line
        assert "Line 1 Line 2 Line 3" in ab_line

    def test_multiple_authors_each_get_au_tag(self) -> None:
        meta = CitationMetadata(
            creators=[
                CitationCreator(name="A A"),
                CitationCreator(name="B B"),
            ],
            title="T",
            publication_year=2026,
        )
        au_lines = [ln for ln in format_ris(meta, _ctx()).splitlines() if ln.startswith("AU  - ")]
        assert au_lines == ["AU  - A A", "AU  - B B"]

    def test_url_suppressed_when_doi_present(self) -> None:
        # Parity with BibTeX + APA + Chicago — emitting both DO
        # and UR to Zotero / EndNote surfaces two "links" where
        # one is the DOI and one is the internal publication
        # page, which is misleading.
        meta = CitationMetadata(
            creators=[CitationCreator(name="X")],
            title="T",
            publication_year=2026,
            doi="10.1234/abcd",
        )
        out = format_ris(meta, _ctx(default_url="https://x.example.com/p/1"))
        assert any(ln.startswith("DO  - ") for ln in out.splitlines())
        assert not any(ln.startswith("UR  - ") for ln in out.splitlines())

    def test_subjects_each_get_kw_tag(self) -> None:
        meta = CitationMetadata(
            creators=[CitationCreator(name="X")],
            title="T",
            publication_year=2026,
            subjects=["privacy", "ethics"],
        )
        kw_lines = [ln for ln in format_ris(meta, _ctx()).splitlines() if ln.startswith("KW  - ")]
        assert kw_lines == ["KW  - privacy", "KW  - ethics"]
