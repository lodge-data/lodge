"""Advise when an app's source types explanatory sentences onto the screen.

People open an app for its records. Notes about where the data came from, what a
heading means or what was left out go stale in the source and crowd the page.
"""

from __future__ import annotations

import re
from collections.abc import Mapping

from backend.modules.app_workspaces.static_analysis_types import Finding

_MIN_WORDS = 7
_MAX_QUOTED = 3
_MARKUP_EXTENSIONS = (".tsx", ".jsx")

_ELEMENT_TEXT = re.compile(
    r"<(?P<tag>p|small|span|div|h[1-6])\b(?P<attrs>[^<>]*)>(?P<text>[^<>]+)</(?P=tag)>"
)
_NOTE_PROP = re.compile(
    r"""\b(?:description|subtitle|subheading|caption|note|hint|helperText)"""
    r"""\s*[=:]\s*\{?\s*(?P<quote>["'`])(?P<text>[^"`\n]+?)(?P=quote)"""
)
_EXPRESSION = re.compile(r"\{[^{}]*\}")
_WORD = re.compile(r"[A-Za-z][A-Za-z'’-]*")
# Words a note about the data uses. Plain element text needs one; a heading's
# description is a note by position.
_ABOUT_THE_DATA = re.compile(
    r"\b(?:snapshot|as of|based on|not (?:a |the )?live|live (?:system|feed|data)|exclud\w+"
    r"|left out|shown here|not shown|uploaded|imported|updated from|comes? from|read from"
    r"|reflects?|calculated|derived|worked out)\b",
    re.IGNORECASE,
)
_ASKS_OR_EMPTY = re.compile(r"\?|^(?:No|Nothing)\b")
# An empty, loading or failed state is where a sentence belongs.
_STATE_MARK = re.compile(r"""role=["'](?:alert|status)["']|empty|error|loading""", re.IGNORECASE)


def _sentence(text: str) -> str | None:
    plain = " ".join(_EXPRESSION.sub(" ", text).split())
    if len(_WORD.findall(plain)) < _MIN_WORDS or _ASKS_OR_EMPTY.search(plain):
        return None
    return plain


def screen_text_findings(source_files: Mapping[str, str]) -> list[Finding]:
    """One finding per file that writes explanatory sentences into its markup."""
    findings: list[Finding] = []
    for path, content in sorted(source_files.items()):
        if not isinstance(content, str) or not path.lower().endswith(_MARKUP_EXTENSIONS):
            continue
        texts = [
            match["text"]
            for match in _ELEMENT_TEXT.finditer(content)
            if not _STATE_MARK.search(match["attrs"]) and _ABOUT_THE_DATA.search(match["text"])
        ]
        texts += [match["text"] for match in _NOTE_PROP.finditer(content)]
        sentences = [found for text in texts if (found := _sentence(text))]
        if not sentences:
            continue
        quoted = "; ".join(f'"{text[:90]}"' for text in sentences[:_MAX_QUOTED])
        more = len(sentences) - _MAX_QUOTED
        findings.append(
            Finding(
                kind="explanatory_text",
                path=path,
                message=(
                    f"{path} writes sentences onto the screen: {quoted}"
                    + (f" and {more} more" if more > 0 else "")
                    + ". Remove notes about the data's source or freshness, what a section "
                    "means or what is left out. Let the headings and records say it, and tell "
                    "the person the rest in chat."
                ),
            )
        )
    return findings


__all__ = ["screen_text_findings"]
