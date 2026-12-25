"""Locate hunks in a file and splice in their replacements.

Shared by both accepted patch formats. Context is located by falling through
progressively looser comparisons (exact, ignore trailing space, ignore
surrounding space, normalize Unicode punctuation), so a hunk whose context
drifted only in whitespace or quote style still applies.
"""

from __future__ import annotations

import unicodedata
from collections.abc import Callable, Iterator
from typing import Sequence

from backend.modules.app_workspaces.patch_operations import Chunk, SourcePatchError
from backend.modules.app_workspaces.source_diff import split_lines

# Unicode code points that models routinely substitute for their ASCII
# equivalents when echoing context lines back in a patch.
_PUNCTUATION_FOLDING = {
    # Dashes and hyphens.
    **{code: "-" for code in (*range(0x2010, 0x2016), 0x2212)},
    # Single quotes.
    **{code: "'" for code in range(0x2018, 0x201C)},
    # Double quotes.
    **{code: '"' for code in range(0x201C, 0x2020)},
    # Non-breaking and typographic spaces.
    **{code: " " for code in (0x00A0, *range(0x2002, 0x200B), 0x202F, 0x205F, 0x3000)},
}


def apply_chunks(path: str, content: str, chunks: tuple[Chunk, ...]) -> str:
    if not chunks:
        return content
    final_newline = content.endswith("\n")
    lines = split_lines(content)
    replacements = _compute_replacements(path, lines, chunks)
    # Descending order so an earlier edit never shifts a later one's index.
    ordered = sorted(replacements, key=lambda item: item[0], reverse=True)
    for start, old_length, new_lines in ordered:
        lines[start : start + old_length] = new_lines
    for chunk in chunks:
        if chunk.final_newline is not None:
            final_newline = chunk.final_newline
    rendered = "\n".join(lines)
    return rendered + ("\n" if final_newline else "")


def _compute_replacements(
    path: str,
    lines: list[str],
    chunks: tuple[Chunk, ...],
) -> list[tuple[int, int, list[str]]]:
    haystack = _Haystack(lines)
    replacements: list[tuple[int, int, list[str]]] = []
    cursor = 0
    for number, chunk in enumerate(chunks, start=1):
        start = _after_contexts(path, haystack, chunk, cursor)
        if not chunk.old_lines:
            insertion = _insertion_point(chunk, start, cursor, len(lines))
            replacements.append((insertion, 0, list(chunk.new_lines)))
            continue
        # A located ``@@`` hint picks the first match after it.
        anchored = start != cursor
        found, old_lines, new_lines = _locate(path, number, haystack, chunk, start, anchored)
        if found is None and anchored and chunk.optional_contexts:
            # A heuristic ``@@`` section hint that led somewhere the hunk is
            # not; the context lines themselves still decide.
            found, old_lines, new_lines = _locate(path, number, haystack, chunk, cursor, False)
        if found is None:
            raise _unmatched(path, number, haystack, chunk.old_lines, start)
        replacements.append((found, len(old_lines), new_lines))
        cursor = found + len(old_lines)
    return replacements


def _after_contexts(path: str, haystack: _Haystack, chunk: Chunk, cursor: int) -> int:
    """Where the hunk's search starts once its ``@@`` hints are applied."""

    position = cursor
    for context in chunk.contexts:
        found = haystack.seek_context(context, position)
        if found is None:
            if chunk.optional_contexts:
                return cursor
            raise SourcePatchError(f"hunk context not found in {path}: {context!r}")
        position = found + 1
    return position


def _insertion_point(chunk: Chunk, start: int, cursor: int, length: int) -> int:
    """A pure insertion lands just after the context that located it.

    Without a context anchor, a unified diff's header line number is the only
    position given; an envelope hunk with no anchor at all appends to the file.
    """

    if start != cursor:
        return start
    if chunk.line_hint is not None:
        return min(max(chunk.line_hint - 1, cursor), length)
    return start if chunk.contexts else length


def _locate(
    path: str, number: int, haystack: _Haystack, chunk: Chunk, start: int, anchored: bool
) -> tuple[int | None, list[str], list[str]]:
    old_lines = list(chunk.old_lines)
    new_lines = list(chunk.new_lines)
    found = _find(path, number, haystack, chunk, old_lines, start, anchored)
    if found is None and old_lines[-1] == "":
        # The trailing empty string stands for the file's final newline,
        # which split_lines() never produces. Retry without it.
        old_lines = old_lines[:-1]
        if new_lines and new_lines[-1] == "":
            new_lines = new_lines[:-1]
        found = _find(path, number, haystack, chunk, old_lines, start, anchored)
    return found, old_lines, new_lines


def _find(
    path: str,
    number: int,
    haystack: _Haystack,
    chunk: Chunk,
    old_lines: list[str],
    start: int,
    anchored: bool,
) -> int | None:
    """One rule for both formats: context that matches several places is
    refused unless something picks one. An ``@@`` hint picks the first match
    after it, a unified-diff line number picks the nearest, and ``*** End of
    File`` picks the tail."""

    near = chunk.line_hint - 1 if chunk.line_hint is not None else None
    found = haystack.find(old_lines, start, near=near, tail=chunk.is_end_of_file)
    if len(found) < 2 or anchored:
        return found[0] if found else None
    raise SourcePatchError(
        f"hunk {number} for {path} is ambiguous: its context matches more than one place "
        f"(lines {found[0] + 1} and {found[1] + 1}). Add context lines or an '@@ <enclosing "
        "line>' hint, or in a unified diff keep the '@@ -<line>,<count> +<line>,<count> @@' "
        "header so the nearest match is used"
    )


def _unmatched(
    path: str, number: int, haystack: _Haystack, old_lines: list[str], start: int
) -> SourcePatchError:
    matched = haystack.longest_matching_prefix(old_lines, start)
    position = (
        "it is the hunk's first context or removed line"
        if matched == 0
        else f"the {matched} line(s) before it matched"
    )
    return SourcePatchError(
        f"hunk {number} does not apply cleanly to {path}: the first unmatched line is "
        f"{old_lines[matched]!r} ({position}). Re-read {path} and copy context lines from it"
    )


# Comparisons from strictest to loosest. A hunk is located by the first pass
# that matches, so a patch whose context drifted only in whitespace or quote
# style still applies rather than forcing a whole-file rewrite.
_COMPARISONS: tuple[Callable[[str], str], ...] = (
    lambda value: value,
    lambda value: value.rstrip(),
    lambda value: value.strip(),
    lambda value: _normalize(value),
)


class _Haystack:
    """One file's lines, with each comparison pass transformed at most once.

    A patch touches the same file from several hunks, and each hunk may fall
    through several passes. Transforming per candidate window instead made the
    cost scale with pattern length and hunk count for no benefit.
    """

    def __init__(self, lines: Sequence[str]) -> None:
        self._lines = lines
        self._transformed: dict[int, list[str]] = {}

    def _pass_lines(self, pass_index: int) -> list[str]:
        cached = self._transformed.get(pass_index)
        if cached is None:
            compare = _COMPARISONS[pass_index]
            cached = [compare(line) for line in self._lines]
            self._transformed[pass_index] = cached
        return cached

    def find(
        self,
        pattern: Sequence[str],
        start: int,
        *,
        near: int | None = None,
        tail: bool = False,
    ) -> list[int]:
        """Where ``pattern`` starts at or after ``start``, loosening as needed.

        Returns the first two matches under the strictest pass that finds any,
        which is all an ambiguity check needs. ``near`` searches outward from
        that index and returns the closest match alone; ``tail`` tries the
        file's end first and returns it alone when it matches.
        """

        if not pattern:
            return [start]
        last = len(self._lines) - len(pattern)
        if last < start:
            return []
        for pass_index in range(len(_COMPARISONS)):
            compare = _COMPARISONS[pass_index]
            expected = [compare(item) for item in pattern]
            transformed = self._pass_lines(pass_index)
            if tail and _matches_at(transformed, expected, last):
                return [last]
            if near is not None:
                candidates = _outward(near, start, last)
                closest = next(
                    (i for i in candidates if _matches_at(transformed, expected, i)), None
                )
                if closest is not None:
                    return [closest]
                continue
            found: list[int] = []
            for index in range(start, last + 1):
                if _matches_at(transformed, expected, index):
                    found.append(index)
                    if len(found) == 2:
                        break
            if found:
                return found
        return []

    def longest_matching_prefix(self, pattern: Sequence[str], start: int) -> int:
        """How many leading lines of ``pattern`` match together somewhere.

        Only the loosest pass is scanned: a prefix that matches under any
        stricter comparison also matches under it. One scan, measuring each
        candidate with slice comparisons, keeps this failure-only diagnostic
        about as cheap as one search.
        """

        compare = _COMPARISONS[-1]
        expected = [compare(item) for item in pattern]
        transformed = self._pass_lines(len(_COMPARISONS) - 1)
        best = 0
        for index in range(start, len(transformed)):
            if transformed[index] != expected[0]:
                continue
            best = max(best, _common_prefix(transformed, expected, index))
            if best == len(expected):
                break
        return best

    def seek_context(self, context: str, start: int) -> int | None:
        """Locate an ``@@`` hint, which names a region rather than quoting a line.

        A whole-line match is preferred so a hint copied verbatim behaves
        exactly as it does in Codex, but a hint like ``@@ function App`` names
        the enclosing declaration, so containment is accepted as a fallback.
        """

        exact = self.find([context], start)
        if exact:
            return exact[0]
        needle = _normalize(context)
        if not needle:
            return None
        normalized = self._pass_lines(len(_COMPARISONS) - 1)
        return next(
            (index for index in range(start, len(normalized)) if needle in normalized[index]),
            None,
        )


def _matches_at(transformed: Sequence[str], expected: Sequence[str], index: int) -> bool:
    # Gate on the first line, then compare the window as one slice: the slice
    # comparison runs in C and is far faster than a Python loop that exits
    # early, even though it copies references.
    return transformed[index] == expected[0] and (
        transformed[index : index + len(expected)] == expected
    )


def _common_prefix(transformed: Sequence[str], expected: Sequence[str], index: int) -> int:
    """Length of the shared prefix at ``index``, by galloping slice comparisons."""

    limit = min(len(expected), len(transformed) - index)
    low, step = 0, 1
    while low + step <= limit and (
        transformed[index + low : index + low + step] == expected[low : low + step]
    ):
        low += step
        step *= 2
    high = min(low + step, limit + 1)
    # ``low`` matches and ``high`` does not; bisect the gap.
    while high - low > 1:
        middle = (low + high) // 2
        if transformed[index : index + middle] == expected[:middle]:
            low = middle
        else:
            high = middle
    return low


def _outward(near: int, low: int, high: int) -> Iterator[int]:
    """Indexes in ``[low, high]`` by distance from ``near``, the lower first on ties."""

    near = min(max(near, low), high)
    yield near
    for distance in range(1, high - low + 1):
        below, above = near - distance, near + distance
        if below < low and above > high:
            return
        if below >= low:
            yield below
        if above <= high:
            yield above


def _normalize(value: str) -> str:
    return unicodedata.normalize("NFC", value.strip()).translate(_PUNCTUATION_FOLDING)


__all__ = ["apply_chunks"]
