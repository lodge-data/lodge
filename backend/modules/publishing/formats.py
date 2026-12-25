"""Citation string generators — APA / BibTeX / RIS / Chicago.

Pure formatters over :class:`CitationMetadata`. Each format has
its own function so callers can pick one (e.g., an admin UI's
"Copy as BibTeX" button) without paying the cost of the others.

Defaults: when ``title`` is absent the publication's ``label``
is used (callers pass it in). When ``publication_year`` is
absent the row's ``created_at`` year is used. When ``publisher``
is absent the app name ("Lodge") is used — research
deployments are self-hosted per-org so a generic publisher is
defensible; operators who want their org name override via the
CitationMetadata field.

Escaping rules:

- **BibTeX**: entries must escape ``{}`` in author names and
  values. LaTeX-special chars (``&``, ``%``, ``#``, ``$``,
  ``_``, ``^``, ``~``) are backslash-escaped.
- **RIS**: tags use the ``TY  - ``/``ER  - `` line format; no
  special escaping but values must not contain newlines (we
  replace with spaces).
- **APA / Chicago**: plain text; no escaping, but the author
  name order swap (``Last, F. M.``) is format-specific.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime
from typing import Optional

from backend.models.publishing import CitationCreator, CitationMetadata


@dataclass(frozen=True)
class PinnedVersion:
    """Version-anchor info surfaced inside a citation string.

    Set from :class:`PinnedVersionInfo` on the detail endpoint.
    When present, formatters add a short "Version N, retrieved
    YYYY-MM-DD" suffix so a reader following a DOI knows which
    immutable checkpoint the citation points to."""

    version_number: int
    captured_at: date


@dataclass(frozen=True)
class FormatContext:
    """Fallbacks the formatters reach for when CitationMetadata
    omits a field. Supplied by the caller (endpoint / admin UI)
    from the ``PublishedDataset`` row + tenant config."""

    default_title: str  # usually the publication's ``label``
    default_publisher: str = "Lodge"
    default_year: Optional[int] = None  # usually ``created_at.year``
    default_url: Optional[str] = None  # canonical pub URL for web-style citations
    pinned_version: Optional[PinnedVersion] = None  # 12.7 checkpoint anchor


def _resolve_title(meta: CitationMetadata, ctx: FormatContext) -> str:
    return meta.title or ctx.default_title


def _resolve_year(meta: CitationMetadata, ctx: FormatContext) -> str:
    if meta.publication_year is not None:
        return str(meta.publication_year)
    if ctx.default_year is not None:
        return str(ctx.default_year)
    # Final fallback — the calling endpoint always has a
    # created_at to use, so this branch is defensive.
    return str(datetime.now().year)


def _resolve_publisher(meta: CitationMetadata, ctx: FormatContext) -> str:
    return meta.publisher or ctx.default_publisher


def _apa_author_name(creator: CitationCreator) -> str:
    """Reformat ``Jane Marie Doe`` as ``Doe, J. M.`` per APA 7.
    Single-word names (``Cher``) stay as-is — the APA style
    guide is silent on mononyms and the best convention is to
    leave them untouched."""
    name = creator.name.strip()
    parts = name.split()
    if len(parts) < 2:
        return name
    last = parts[-1]
    initials = " ".join(f"{p[0]}." for p in parts[:-1] if p)
    return f"{last}, {initials}"


def _join_authors_apa(creators: list[CitationCreator]) -> str:
    """APA 7 uses ``, & `` before the final author and ``, ``
    between earlier ones. For >20 authors APA truncates with an
    ellipsis; the threshold is hard-coded at 20."""
    if not creators:
        return ""
    formatted = [_apa_author_name(c) for c in creators]
    if len(formatted) == 1:
        return formatted[0]
    if len(formatted) == 2:
        return f"{formatted[0]}, & {formatted[1]}"
    if len(formatted) <= 20:
        return ", ".join(formatted[:-1]) + f", & {formatted[-1]}"
    # APA 7 rule for 21+ authors: list first 19, ellipsis, final.
    # Use the Unicode ellipsis (U+2026) per the APA 7 Publication
    # Manual §9.8 — ASCII "..." is tolerated by most CSL engines
    # but would fail a strict institutional citation validator.
    head = ", ".join(formatted[:19])
    return f"{head}, \u2026 {formatted[-1]}"


def _pin_suffix(ctx: FormatContext) -> str:
    """Shared " [Version N, retrieved YYYY-MM-DD]" suffix. Omitted
    when no pin is set so publications created before pinning was
    introduced render identically to before. The leading space keeps
    each formatter's caller code
    a plain ``+= _pin_suffix(ctx)``."""
    if ctx.pinned_version is None:
        return ""
    pv = ctx.pinned_version
    return f" [Version {pv.version_number}, retrieved {pv.captured_at.isoformat()}]"


def format_apa(meta: CitationMetadata, ctx: FormatContext) -> str:
    """APA 7-style string. Example output:
    ``Doe, J. M., & Smith, A. (2026). Title. Lodge.``"""
    authors = _join_authors_apa(meta.creators) or "Anonymous"
    title = _resolve_title(meta, ctx)
    year = _resolve_year(meta, ctx)
    publisher = _resolve_publisher(meta, ctx)
    base = f"{authors} ({year}). {title}. {publisher}."
    if meta.doi:
        base += f" https://doi.org/{meta.doi}"
    elif ctx.default_url:
        base += f" {ctx.default_url}"
    base += _pin_suffix(ctx)
    return base


def _chicago_author_name(creator: CitationCreator, *, first: bool) -> str:
    """Chicago (author-date) inverts the FIRST author's name
    (``Last, First Middle``) but leaves subsequent authors in
    natural order (``First Middle Last``). This differs from APA
    which inverts every author."""
    name = creator.name.strip()
    parts = name.split()
    if len(parts) < 2:
        return name
    if first:
        last = parts[-1]
        rest = " ".join(parts[:-1])
        return f"{last}, {rest}"
    return name


def format_chicago(meta: CitationMetadata, ctx: FormatContext) -> str:
    """Chicago (author-date) citation string."""
    if not meta.creators:
        authors_str = "Anonymous"
    else:
        parts = [_chicago_author_name(c, first=(i == 0)) for i, c in enumerate(meta.creators)]
        if len(parts) == 1:
            authors_str = parts[0]
        elif len(parts) == 2:
            authors_str = f"{parts[0]}, and {parts[1]}"
        else:
            authors_str = ", ".join(parts[:-1]) + f", and {parts[-1]}"
    title = _resolve_title(meta, ctx)
    year = _resolve_year(meta, ctx)
    publisher = _resolve_publisher(meta, ctx)
    base = f"{authors_str}. {year}. \u201c{title}.\u201d {publisher}."
    if meta.doi:
        base += f" https://doi.org/{meta.doi}."
    elif ctx.default_url:
        base += f" {ctx.default_url}."
    base += _pin_suffix(ctx)
    return base


# LaTeX-special characters that must be escaped inside a BibTeX
# value to round-trip through the BibTeX compiler correctly.
# Order matters — the backslash MUST be escaped first so that
# the later replacements don't double-escape the backslashes we
# just inserted.
_BIBTEX_SPECIAL = [
    ("\\", "\\textbackslash{}"),
    ("&", "\\&"),
    ("%", "\\%"),
    ("#", "\\#"),
    ("$", "\\$"),
    ("_", "\\_"),
    ("^", "\\^{}"),
    ("~", "\\~{}"),
    ("{", "\\{"),
    ("}", "\\}"),
]


def _bibtex_escape(value: str) -> str:
    out = value
    for needle, repl in _BIBTEX_SPECIAL:
        out = out.replace(needle, repl)
    return out


def _bibtex_citekey(meta: CitationMetadata, ctx: FormatContext) -> str:
    """Generate a stable BibTeX cite-key. Pattern: first author
    lastname, 4-digit year, first 3 title words (alpha only).
    Mirrors Zotero + Papers conventions so a user re-importing
    into their own reference manager keeps the same keys."""
    first_author_raw = "Anon"
    if meta.creators:
        name_parts = meta.creators[0].name.strip().split()
        if name_parts:
            first_author_raw = name_parts[-1]
    # Scrub non-alphanumeric FIRST (so the ASCII-strip behavior
    # on each component is explicit), then fall back to a UTF-8
    # hex prefix when the scrub empties a non-ASCII name like a
    # CJK surname. Without this, every CJK-authored paper with
    # similar titles in the same year collides to the same key.
    safe_author = re.sub(r"[^A-Za-z0-9]", "", first_author_raw)
    if not safe_author:
        safe_author = first_author_raw.encode("utf-8").hex()[:8] or "Anon"
    year = _resolve_year(meta, ctx)
    title_words = re.findall(r"[A-Za-z]+", _resolve_title(meta, ctx))[:3]
    title_fragment = "".join(w.capitalize() for w in title_words) or "Untitled"
    safe = f"{safe_author}{year}{title_fragment}"
    return safe or "Untitled"


def format_bibtex(meta: CitationMetadata, ctx: FormatContext) -> str:
    """BibTeX ``@misc`` entry. The resource type maps to a BibTeX
    entry type via ``_RESOURCE_TYPE_TO_BIBTEX``; unknown falls
    back to ``@misc``."""
    entry_type = {
        "Dataset": "misc",
        "Report": "techreport",
        "Text": "article",
        "Software": "misc",
        "Workflow": "misc",
        "Collection": "misc",
        "Other": "misc",
    }.get(meta.resource_type or "", "misc")

    citekey = _bibtex_citekey(meta, ctx)
    fields: list[tuple[str, str]] = []
    if meta.creators:
        # BibTeX uses `` and `` as the author separator.
        joined = " and ".join(c.name for c in meta.creators)
        fields.append(("author", joined))
    fields.append(("title", _resolve_title(meta, ctx)))
    fields.append(("year", _resolve_year(meta, ctx)))
    fields.append(("publisher", _resolve_publisher(meta, ctx)))
    if meta.doi:
        fields.append(("doi", meta.doi))
    if ctx.default_url and not meta.doi:
        fields.append(("url", ctx.default_url))
    # Prefer the live pin when both are present — pin is an objective
    # checkpoint identifier; ``meta.version`` is a free-form label.
    if ctx.pinned_version is not None:
        pv = ctx.pinned_version
        fields.append(
            (
                "note",
                f"Version {pv.version_number}, retrieved {pv.captured_at.isoformat()}",
            )
        )
    if meta.version:
        fields.append(("version", meta.version))
    if meta.subjects:
        fields.append(("keywords", ", ".join(meta.subjects)))

    lines = [f"@{entry_type}{{{citekey},"]
    for field_name, field_value in fields:
        lines.append(f"  {field_name} = {{{_bibtex_escape(field_value)}}},")
    lines.append("}")
    return "\n".join(lines)


def _ris_line(tag: str, value: str) -> str:
    """RIS lines are ``TY  - <value>`` with exactly two spaces
    before the dash. Newlines in the value would break the
    format; we replace with single spaces."""
    collapsed = value.replace("\r\n", " ").replace("\n", " ")
    return f"{tag}  - {collapsed}"


def format_ris(meta: CitationMetadata, ctx: FormatContext) -> str:
    """RIS entry. Type-code mapping hews to the EndNote subset
    most reference managers recognize."""
    ris_type = {
        "Dataset": "DATA",
        "Report": "RPRT",
        "Text": "JOUR",
        "Software": "COMP",
        "Workflow": "GEN",
        "Collection": "GEN",
        "Other": "GEN",
    }.get(meta.resource_type or "", "GEN")

    lines: list[str] = [_ris_line("TY", ris_type)]
    for creator in meta.creators:
        lines.append(_ris_line("AU", creator.name))
    lines.append(_ris_line("TI", _resolve_title(meta, ctx)))
    lines.append(_ris_line("PY", _resolve_year(meta, ctx)))
    lines.append(_ris_line("PB", _resolve_publisher(meta, ctx)))
    if meta.doi:
        lines.append(_ris_line("DO", meta.doi))
    # URL suppressed when DOI is present — matches the BibTeX +
    # APA + Chicago convention. Emitting both leaves Zotero /
    # EndNote surfacing two "links" where one is the DOI and
    # one is the internal publication page, which is confusing.
    if ctx.default_url and not meta.doi:
        lines.append(_ris_line("UR", ctx.default_url))
    if meta.version:
        lines.append(_ris_line("VL", meta.version))
    # RIS ``M1`` = Number; reference managers treat this as a
    # miscellaneous numeric anchor which is exactly what we want
    # for a version pin without squatting on ``VL``.
    if ctx.pinned_version is not None:
        pv = ctx.pinned_version
        lines.append(
            _ris_line(
                "M1",
                f"Version {pv.version_number}, retrieved {pv.captured_at.isoformat()}",
            )
        )
    for subject in meta.subjects:
        lines.append(_ris_line("KW", subject))
    if meta.abstract:
        lines.append(_ris_line("AB", meta.abstract))
    lines.append(_ris_line("ER", ""))
    return "\n".join(lines)


__all__ = [
    "FormatContext",
    "PinnedVersion",
    "format_apa",
    "format_bibtex",
    "format_chicago",
    "format_ris",
]
