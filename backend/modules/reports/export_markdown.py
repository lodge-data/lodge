"""Markdown parsing and inline markup helpers for report exports."""

from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Block:
    """One renderable block of the parsed body.

    ``level`` is 0 for paragraphs / bullets / numbered / quotes,
    1..4 for H1..H4. ``kind`` is one of:
    ``"heading" | "paragraph" | "bullet" | "numbered" | "quote"``.
    """

    kind: str
    text: str
    level: int = 0


_ATX_RE = re.compile(r"^(#{1,4})\s+(.*\S)\s*$")
_BULLET_RE = re.compile(r"^\s*[-*]\s+(.+)$")
_NUMBERED_RE = re.compile(r"^\s*(\d+)\.\s+(.+)$")
_QUOTE_RE = re.compile(r"^\s*>\s?(.*)$")


def parse_markdown(body: str) -> list[Block]:
    """Parse a markdown subset into a flat block list.

    Block-level only — inline formatting (bold, italic, code, links)
    is preserved as plain text in the block and converted to
    reportlab markup at render time by ``apply_inline_markup``.
    Keeps parsing deterministic and the rendered output free of HTML
    surprises that aren't documented in the export module header.
    """
    blocks: list[Block] = []
    paragraph_lines: list[str] = []

    def flush_paragraph() -> None:
        if paragraph_lines:
            blocks.append(Block("paragraph", " ".join(paragraph_lines)))
            paragraph_lines.clear()

    for raw in body.splitlines():
        stripped = raw.strip()
        if not stripped:
            flush_paragraph()
            continue
        heading_match = _ATX_RE.match(stripped)
        if heading_match:
            flush_paragraph()
            blocks.append(
                Block(
                    "heading",
                    heading_match.group(2).strip(),
                    level=len(heading_match.group(1)),
                )
            )
            continue
        # Numbered list comes BEFORE bullet so the regex isn't
        # ambiguous. The captured digit is discarded — reportlab
        # renders consecutive numbered items with its own counter
        # by relying on bulletText we set per item in the renderer.
        numbered_match = _NUMBERED_RE.match(raw)
        if numbered_match:
            flush_paragraph()
            blocks.append(Block("numbered", numbered_match.group(2).strip()))
            continue
        bullet_match = _BULLET_RE.match(raw)
        if bullet_match:
            flush_paragraph()
            blocks.append(Block("bullet", bullet_match.group(1).strip()))
            continue
        quote_match = _QUOTE_RE.match(stripped)
        if quote_match:
            flush_paragraph()
            blocks.append(Block("quote", quote_match.group(1).strip()))
            continue
        paragraph_lines.append(stripped)
    flush_paragraph()
    return blocks


# Inline markdown → reportlab markup. Applied AFTER xml-escape so the
# input is already safe — these regexes only generate reportlab tags
# that the input cannot have smuggled in. Bold runs first so ``*`` in
# a ``**bold**`` doesn't get eaten by the italic pass.
_BOLD_RE = re.compile(r"\*\*([^\*\n]+?)\*\*")
_BOLD_UNDERSCORE_RE = re.compile(r"__([^_\n]+?)__")
_ITALIC_RE = re.compile(r"(?<![\*])\*([^\*\n]+?)\*(?!\*)")
_ITALIC_UNDERSCORE_RE = re.compile(r"(?<![_])_([^_\n]+?)_(?!_)")
_CODE_RE = re.compile(r"`([^`\n]+?)`")
_LINK_RE = re.compile(r"\[([^\]]+?)\]\(([^\)\s]+?)\)")


def apply_inline_markup(escaped: str) -> str:
    """Translate inline markdown into reportlab markup tags.

    Input must already be xml-escaped. The order matters:
    code spans are protected first so emphasis markers inside code
    (for example ``project.member.*``) stay literal. Bold and italic
    then run, and links run last so a ``[**bold**](url)`` link reads
    correctly even though the inner markdown has been transformed.
    """
    code_spans: list[str] = []

    def stash_code(match: re.Match[str]) -> str:
        code_spans.append(match.group(1))
        return f"\x00CODE{len(code_spans) - 1}\x00"

    escaped = _CODE_RE.sub(stash_code, escaped)
    escaped = _BOLD_RE.sub(r"<b>\1</b>", escaped)
    escaped = _BOLD_UNDERSCORE_RE.sub(r"<b>\1</b>", escaped)
    escaped = _ITALIC_RE.sub(r"<i>\1</i>", escaped)
    escaped = _ITALIC_UNDERSCORE_RE.sub(r"<i>\1</i>", escaped)
    # reportlab's <link> tag accepts an href and a color; we keep
    # the link visually distinct without underline (reportlab's
    # default underline rendering is fragile across font fallbacks).
    escaped = _LINK_RE.sub(
        r'<link href="\2" color="#1d4ed8">\1</link>',
        escaped,
    )
    for index, code in enumerate(code_spans):
        escaped = escaped.replace(f"\x00CODE{index}\x00", f'<font face="Courier">{code}</font>')
    return escaped
