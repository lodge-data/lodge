"""Shared "this still looks like a blank template" signals used by the docx
and pptx structural scans in deliverable verification.

Advisory only: they tell the agent the deliverable still looks unfilled (so it
keeps working), not a hard gate. Kept in one place so the docx and pptx scans
flag the same leftover-template patterns instead of drifting apart.
"""

from __future__ import annotations

import re

#: Leftover-placeholder regexes: xxxxx fill markers, [insert ...], <placeholder>,
#: TODO/TBD/FIXME, and {{ jinja-style }} tokens.
PLACEHOLDER_PATTERNS = (
    re.compile(r"x{4,}", re.IGNORECASE),
    re.compile(r"\[[^\]]{0,40}\]"),
    re.compile(r"<[^>]{0,40}>"),
    re.compile(r"\b(?:TODO|TBD|FIXME|PLACEHOLDER|LOREM IPSUM)\b", re.IGNORECASE),
    re.compile(r"\{\{[^}]{0,40}\}\}"),
)

#: Table-cell values that read as "not filled in".
EMPTY_CELL_VALUES = {"", "-", "n/a", "tbd", "xxxxx"}

#: Body text shorter than this is a heading/caption/stub — legitimate to
#: repeat, so it never counts as padding.
REPEAT_MIN_CHARS = 60


def collect_placeholders(text: str, sink: list[str], *, limit: int = 25) -> None:
    """Append leftover-placeholder snippets found in ``text`` to ``sink``.

    Each match is trimmed to 60 chars; collection stops once ``sink`` reaches
    ``limit`` so a pathological document can't balloon the report.
    """
    for pattern in PLACEHOLDER_PATTERNS:
        for match in pattern.findall(text):
            snippet = (match if isinstance(match, str) else " ".join(match)).strip()
            if snippet and len(sink) < limit:
                sink.append(snippet[:60])
