"""Normalised verbatim matching for quotations against source text.

A quote is "verbatim" when it appears in the source after both sides are put
through the same normalisation. The normalisation absorbs the differences a
faithful copy picks up between a parsed page and a quotation, and nothing else:

1. Compatibility folding (Unicode NFKC), applied to each base character
   together with the combining marks that follow it, so a decomposed accent
   (``e`` and U+0301) and a precomposed one (``é``) read the same. This also
   folds ligatures ("fi" ligature to "fi"), full-width forms, the ellipsis
   character to "...", and non-breaking and other exotic spaces to a space.
2. Typographic quote marks fold to ASCII: single curly quotes, primes and low
   quotes become ``'``, and double curly quotes, double primes, low double
   quotes and guillemets become ``"``.
3. Dashes fold to ``-``: hyphen, non-breaking hyphen, figure dash, en dash,
   em dash, horizontal bar and minus sign.
4. Soft hyphens are removed.
5. A hyphen at a line break between two letters ("recog-\\nnised") may be read
   either way: joined into one word ("recognised") or kept as a hyphen with the
   line break dropped ("well-known"). Each such hyphen is decided on its own,
   so one quote can join one and keep another.
6. Every run of whitespace becomes one space, and leading and trailing
   whitespace is dropped.

Case, punctuation other than quote marks and dashes, digits and word order are
never changed, so a paraphrase or a changed number is a mismatch. A match must
also start and end on a word boundary: "$4.2" is not found in "$4.25", and
"2 million" is not found in "4.2 million".

Every normalised character keeps the span of source characters it came from,
so a match maps back to exact source offsets.
"""

from __future__ import annotations

import bisect
import re
import unicodedata
from collections.abc import Iterator
from dataclasses import dataclass
from functools import lru_cache
from typing import Literal

Hyphenation = Literal["joined", "kept"]

_QUOTE_FOLDS = {
    "‘": "'",
    "’": "'",
    "‚": "'",
    "‛": "'",
    "′": "'",
    "´": "'",
    "`": "'",
    "“": '"',
    "”": '"',
    "„": '"',
    "‟": '"',
    "″": '"',
    "«": '"',
    "»": '"',
}
_DASH_FOLDS = {
    "‐": "-",
    "‑": "-",
    "‒": "-",
    "–": "-",
    "—": "-",
    "―": "-",
    "−": "-",
}
_SOFT_HYPHEN = "­"
_LINE_BREAK_HYPHENS = frozenset({"-", _SOFT_HYPHEN, "‐"})
_LINE_BREAKS = frozenset({"\n", "\r", " ", " ", "\x0b", "\x0c", "\x85"})
# Stands for a line-break hyphen in the internal matching form. It is a
# private-use code point that never occurs in folded text: an input U+E000 or
# U+E001 is escaped into a pair starting with U+E001 (see ``_fold_cluster``),
# so the input stays distinct from the marker and from every other character.
_MARK = ""
_ESCAPE = ""
_ESCAPES = {_MARK: _ESCAPE + "", _ESCAPE: _ESCAPE + _ESCAPE}
# Between two digits these keep one number going: 4.2, 1,000, 1/2, 10:30, 1-2.
_NUMBER_JOINERS = frozenset(".,/:-")
# Before a number, a sign is part of it: the quote "4.2%" is not "-4.2%".
_NUMBER_SIGNS = frozenset("-+")
# Compatibility forms whose plain reading is a different value. NFKC reads
# "5²" as "52" and "①" as "1", so these are kept as they are.
_VALUE_CHANGING_FORMS = ("<super>", "<sub>", "<circle>", "<fraction>")


# Starters (canonical combining class 0) that NFC can join to the character
# before them: the second half of a canonical composition (Hangul medial vowels
# and final consonants, and vowel and length signs in Indic and other scripts),
# and those whose decomposition begins with a combining mark. Every other
# starter begins a fresh cluster, which is what keeps normalisation from running
# NFC across every pair of characters. Generated from the Unicode 17.0.0
# database. Compositions are stable across Unicode versions, so this is complete
# for that version and every earlier one; a newer database is scanned instead.
_COMPOSING_STARTERS_VERSION = (17, 0, 0)
_COMPOSING_STARTER_TABLE = frozenset(
    [chr(code) for code in range(0x1161, 0x1176)]  # Hangul medial vowels
    + [chr(code) for code in range(0x11A8, 0x11C3)]  # Hangul final consonants
    + [
        chr(code)
        for code in (
            0x09BE, 0x09D7, 0x0B3E, 0x0B56, 0x0B57, 0x0BBE, 0x0BD7, 0x0CC2,
            0x0CD5, 0x0CD6, 0x0D3E, 0x0D57, 0x0DCF, 0x0DDF, 0x0F73, 0x0F75,
            0x0F81, 0x102E, 0x1B35, 0x11127, 0x1133E, 0x11357, 0x113B8, 0x113BB,
            0x113C2, 0x113C9, 0x114B0, 0x114BA, 0x114BD, 0x115AF, 0x11930, 0x1611E,
            0x1611F, 0x16120, 0x16129, 0x16D67,
        )
    ]
)  # fmt: skip


def _scan_composing_starters() -> frozenset[str]:
    """Every starter that NFC can join to a preceding character, read from the
    running Unicode database."""
    found = {chr(code) for code in range(0x1161, 0x1176)}
    found.update(chr(code) for code in range(0x11A8, 0x11C3))
    for code in range(0x110000):
        char = chr(code)
        decomposition = unicodedata.decomposition(char)
        if not decomposition or decomposition.startswith("<"):
            continue
        parts = [chr(int(part, 16)) for part in decomposition.split()]
        leading = unicodedata.normalize("NFD", char)[0]
        if unicodedata.combining(char) == 0 and unicodedata.combining(leading) != 0:
            found.add(char)
        if (
            len(parts) == 2
            and unicodedata.combining(parts[1]) == 0
            and unicodedata.normalize("NFC", "".join(parts)) == char
        ):
            found.add(parts[1])
    return frozenset(found)


def _composing_starters(unidata_version: str) -> frozenset[str]:
    version = tuple(int(part) for part in unidata_version.split("."))
    if version <= _COMPOSING_STARTERS_VERSION:
        return _COMPOSING_STARTER_TABLE
    return _scan_composing_starters()


_COMPOSING_STARTERS = _composing_starters(unicodedata.unidata_version)


@dataclass(frozen=True)
class NormalizedText:
    """Normalised text plus, per character, the source span it came from."""

    text: str
    #: Index of the first source character each normalised character came from.
    source_index: tuple[int, ...]
    #: Index just past the last source character each normalised character
    #: came from. A precomposed character read from a base and its combining
    #: marks ends after the marks.
    source_end: tuple[int, ...]

    def source_span(self, start: int, end: int) -> tuple[int, int]:
        """Map a normalised ``[start, end)`` span to the source span."""
        return self.source_index[start], self.source_end[end - 1]


def _fold_marks(text: str) -> str:
    return "".join(_QUOTE_FOLDS.get(c) or _DASH_FOLDS.get(c) or c for c in text)


@lru_cache(maxsize=8192)
def _fold_cluster(cluster: str) -> str:
    # Cached: a document has a small alphabet, and this runs once per cluster
    # of every normalised source text. Bounded, because a long-running server
    # sees many alphabets.
    folded = _QUOTE_FOLDS.get(cluster) or _DASH_FOLDS.get(cluster)
    if folded is not None:
        return folded
    composed = (
        unicodedata.normalize("NFC", cluster)
        if _changes_value(cluster)
        else unicodedata.normalize("NFKC", cluster)
    )
    # NFKC can itself produce a typographic quote or dash (rare), so fold again.
    result = _fold_marks(composed)
    return "".join(_ESCAPES.get(char, char) for char in result)


def _changes_value(cluster: str) -> bool:
    return any(
        unicodedata.decomposition(char).startswith(_VALUE_CHANGING_FORMS) for char in cluster
    )


def _may_join_previous(char: str) -> bool:
    """Whether ``char`` can belong to the cluster of the character before it.
    No ASCII character can, which keeps plain text on the cheap path."""
    return not char.isascii() and (unicodedata.combining(char) != 0 or char in _COMPOSING_STARTERS)


def _cluster_end(text: str, start: int) -> int:
    """The end of the character at ``start`` and the characters that join it:
    combining marks, and starters that compose with it."""
    end = start + 1
    while end < len(text) and _joins(text[start:end], text[end]):
        end += 1
    return end


def _joins(cluster: str, nxt: str) -> bool:
    """Whether ``nxt`` belongs to ``cluster``. The cheap test runs first, so
    ASCII never reaches the normalisation in ``_composes_onto``."""
    return _may_join_previous(nxt) and (
        unicodedata.combining(nxt) != 0 or _composes_onto(cluster, nxt)
    )


def _composes_onto(cluster: str, nxt: str) -> bool:
    """Whether the starter ``nxt`` changes how ``cluster`` normalises, as a
    Hangul vowel does after a leading consonant, so the two must be normalised
    together."""
    together = unicodedata.normalize("NFC", cluster + nxt)
    apart = unicodedata.normalize("NFC", cluster) + unicodedata.normalize("NFC", nxt)
    return together != apart


def _line_break_hyphen_end(text: str, index: int) -> int | None:
    """When ``text[index]`` is a hyphen that ends a line between two letters,
    the index of the letter that continues the word, otherwise None."""
    if index == 0 or not text[index - 1].isalpha():
        return None
    cursor = index + 1
    saw_line_break = False
    while cursor < len(text) and text[cursor].isspace():
        saw_line_break = saw_line_break or text[cursor] in _LINE_BREAKS
        cursor += 1
    if saw_line_break and cursor < len(text) and text[cursor].isalpha():
        return cursor
    return None


_PLAIN = "p"
_NOT_PLAIN = "x"


def _is_plain(char: str) -> bool:
    """Whether ``char`` normalises to itself whatever surrounds it, so a run of
    such characters can be copied as it is."""
    # The line-break hyphens include the soft hyphen, which is always dropped.
    return (
        char not in _LINE_BREAK_HYPHENS
        and not char.isspace()
        and not _may_join_previous(char)
        and _fold_cluster(char) == char
    )


def _plain_mask(text: str) -> str:
    """``text`` with each plain character written as ``_PLAIN`` and every
    other character as something else, for finding plain runs at C speed."""
    table = {ord(char): _PLAIN if _is_plain(char) else _NOT_PLAIN for char in set(text)}
    return text.translate(table)


def _plain_run_end(text: str, mask: str, start: int) -> int:
    """The end of the plain run at ``start``, short of a last character that
    clusters with what follows it. Equal to ``start`` when that leaves nothing."""
    end = mask.find(_NOT_PLAIN, start)
    if end < 0:
        return len(text)
    if _may_join_previous(text[end]):
        return end - 1
    return end


def _normalize(text: str, hyphen: str | None) -> NormalizedText:
    """Normalise ``text``, writing each line-break hyphen as ``hyphen`` (or dropping it)."""
    chars: list[str] = []
    starts: list[int] = []
    ends: list[int] = []
    pending_space_at: int | None = None
    mask = _plain_mask(text)
    index = 0
    length = len(text)
    while index < length:
        if mask[index] == _PLAIN:
            run_end = _plain_run_end(text, mask, index)
            if run_end > index:
                if pending_space_at is not None:
                    chars.append(" ")
                    starts.append(pending_space_at)
                    ends.append(pending_space_at + 1)
                    pending_space_at = None
                chars.append(text[index:run_end])
                starts.extend(range(index, run_end))
                ends.extend(range(index + 1, run_end + 1))
                index = run_end
                continue
        char = text[index]
        if char in _LINE_BREAK_HYPHENS:
            continuation = _line_break_hyphen_end(text, index)
            if continuation is not None:
                if hyphen is not None:
                    chars.append(hyphen)
                    starts.append(index)
                    ends.append(index + 1)
                pending_space_at = None
                index = continuation
                continue
        if char == _SOFT_HYPHEN:
            index += 1
            continue
        end = _cluster_end(text, index)
        for out in _fold_cluster(char if end == index + 1 else text[index:end]):
            if out.isspace():
                if chars and pending_space_at is None:
                    pending_space_at = index
                continue
            if pending_space_at is not None:
                chars.append(" ")
                starts.append(pending_space_at)
                ends.append(pending_space_at + 1)
                pending_space_at = None
            chars.append(out)
            starts.append(index)
            ends.append(end)
        index = end
    return NormalizedText(
        text="".join(chars),
        source_index=tuple(starts),
        source_end=tuple(ends),
    )


def normalize_quote_text(text: str, *, hyphenation: Hyphenation = "joined") -> NormalizedText:
    """Normalise ``text`` for verbatim matching (see the module docstring).

    ``hyphenation`` selects how every line-break hyphen reads: ``"joined"``
    into one word, or ``"kept"`` as a hyphen with the line break dropped.
    Matching itself decides each hyphen separately.
    """
    if hyphenation not in ("joined", "kept"):
        raise ValueError(f"hyphenation must be 'joined' or 'kept', not {hyphenation!r}")
    return _normalize(text, None if hyphenation == "joined" else "-")


@dataclass(frozen=True)
class QuoteMatch:
    """Where a quote was found: source ``[start, end)`` offsets.

    ``hyphenation`` is ``"kept"`` when the match read at least one line-break
    hyphen in the source as a hyphen, and ``"joined"`` otherwise, including
    when the matched span has no line-break hyphen at all.
    """

    start: int
    end: int
    hyphenation: Hyphenation


_JOIN = "j"
_HYPHEN = "k"
_OPTIONAL_HYPHEN = "o"
# The source characters a hyphen slot can read: a hyphen and the marker.
_RUN_CHARS = "-" + _MARK
_Span = tuple[int, int]


# A run of hyphens and markers, captured.
_GAP = f"([-{_MARK}]*)"


@dataclass(frozen=True)
class _QuotePattern:
    """Match a marked quote against a marked source.

    The quote reads as a chain of slots: each character of the quote, with a
    joiner between every two. A joiner may skip one source line-break hyphen
    (the marker), which is reading it joined. A quote hyphen must read one
    hyphen or marker, and a quote line-break hyphen may read one or nothing.
    A marker read by a hyphen slot is a line-break hyphen kept.

    Hyphen slots and joiners read only hyphens and markers, so the slots
    between two literal characters read exactly the run of hyphens and
    markers between them in the source. Candidates are therefore found with
    ``str.find`` of the literals in the source with its hyphens and markers
    removed (a :class:`_Projection`), each is confirmed by matching
    ``skeleton`` anchored there, which captures every run, and every run is
    then read by :func:`_reading`, which picks the reading a backtracking
    search would find first: each slot reads a character when the rest can
    still match. A quote that occurs nowhere costs one substring search, not
    one regex attempt per source position.
    Reading the slots of one run directly, rather than with a regular
    expression in which a joiner and a hyphen slot can both read the same
    marker, is what keeps a failing search from trying every combination.
    """

    #: The literals in order, each run between them captured, except a lone
    #: joiner, which is matched as an optional marker. Without literals, any
    #: place with as many hyphens and markers as the quote has hyphens.
    skeleton: re.Pattern[str]
    #: Slots before the first literal.
    lead: str
    #: Slots of each captured run between literals, in group order.
    gaps: tuple[str, ...]
    #: Slots after the last literal, or every slot when there is no literal.
    trail: str
    literal_free: bool
    #: Every literal of the quote, in order, with nothing between them.
    literals: str

    @classmethod
    def compile(cls, marked: str) -> _QuotePattern:
        pieces: list[str] = []
        gaps: list[str] = []
        segment: list[str] = []
        lead: str | None = None
        for index, char in enumerate(marked):
            if index:
                segment.append(_JOIN)
            if char == _MARK:
                segment.append(_OPTIONAL_HYPHEN)
                continue
            if char == "-":
                segment.append(_HYPHEN)
                continue
            slots = "".join(segment)
            segment = []
            if lead is None:
                lead = slots
            elif slots == _JOIN:
                pieces.append(f"{_MARK}?")
            else:
                pieces.append(_GAP)
                gaps.append(slots)
            pieces.append(re.escape(char))
        trail = "".join(segment)
        if lead is None:
            required = trail.count(_HYPHEN)
            skeleton = re.compile(f"[-{_MARK}]{{{required}}}")
            return cls(
                skeleton=skeleton, lead="", gaps=(), trail=trail, literal_free=True, literals=""
            )
        if trail:
            pieces.append(_GAP)
        return cls(
            skeleton=re.compile("".join(pieces)),
            lead=lead,
            gaps=tuple(gaps),
            trail=trail,
            literal_free=False,
            literals="".join(char for char in marked if char not in _RUN_CHARS),
        )

    def search(
        self, text: str, projection: _Projection, position: int
    ) -> tuple[int, int, bool] | None:
        """The first match starting at or after ``position``: its span, and
        whether it read a line-break hyphen kept. ``projection`` is
        ``text`` without its hyphens and markers."""
        if self.literal_free:
            found = self.skeleton.search(text, position)
            return None if found is None else self._read_from(text, found.start())
        matches = (
            self._read_candidate(text, projection.positions[candidate], position)
            for candidate in self._candidates(projection, position)
        )
        return next((match for match in matches if match is not None), None)

    def _candidates(self, projection: _Projection, position: int) -> Iterator[int]:
        """Each place at or after ``position`` where the literals occur with
        nothing but hyphens and markers between them, as projection indexes."""
        candidate = projection.text.find(
            self.literals, bisect.bisect_left(projection.positions, position)
        )
        while candidate >= 0:
            yield candidate
            candidate = projection.text.find(self.literals, candidate + 1)

    def _read_candidate(
        self, text: str, anchor: int, position: int
    ) -> tuple[int, int, bool] | None:
        found = self.skeleton.match(text, anchor)
        return None if found is None else self._read_around(text, found, position)

    def _read_from(self, text: str, start: int) -> tuple[int, int, bool]:
        window = text[start : start + len(self.trail)]
        run = window[: len(window) - len(window.lstrip(_RUN_CHARS))]
        spans = _readable_starts(self.trail, run, whole=False)
        # Skipping every optional slot and reading one character per hyphen
        # slot is a reading, so the run the skeleton found always has one.
        assert spans is not None  # mutation-gate: uncovered (an invariant, not a check)
        end, kept = _walk(self.trail, run, spans, 0)
        return start, start + end, kept

    def _read_around(
        self, text: str, found: re.Match[str], position: int
    ) -> tuple[int, int, bool] | None:
        anchor = found.start()
        before = text[max(position, anchor - len(self.lead)) : anchor]
        run = before[len(before.rstrip(_RUN_CHARS)) :]
        lead = _reading(self.lead, run, whole=True)
        if lead is None:
            return None
        offset, _, kept = lead
        middles = found.groups()[: len(self.gaps)]
        for slots, gap in zip(self.gaps, middles, strict=True):
            middle = _reading(slots, gap, whole=True)
            if middle is None or middle[0] != 0:
                return None
            kept = kept or middle[2]
        end = found.end()
        if self.trail:
            group = len(self.gaps) + 1
            trail = _reading(self.trail, found.group(group), whole=False)
            if trail is None:
                return None
            end = found.start(group) + trail[1]
            kept = kept or trail[2]
        return anchor - len(run) + offset, end, kept


@dataclass(frozen=True)
class _Projection:
    """A marked text with its hyphens and markers removed, and where each
    remaining character sits in the marked text."""

    text: str
    positions: tuple[int, ...]

    @classmethod
    def of(cls, marked: str) -> _Projection:
        positions = tuple(index for index, char in enumerate(marked) if char not in _RUN_CHARS)
        return cls(text="".join(marked[index] for index in positions), positions=positions)


def _reading(slots: str, run: str, *, whole: bool) -> tuple[int, int, bool] | None:
    """The first reading of ``run`` by ``slots``, as a backtracking search
    trying each slot's read before its skip would find it.

    With ``whole``, the reading ends at the end of ``run`` and starts at the
    earliest offset that allows it; otherwise it starts at 0 and may end
    anywhere. Returns the start and end offsets and whether a hyphen slot read
    a marker, or None when there is no reading.
    """
    spans = _readable_starts(slots, run, whole=whole)
    if spans is None:
        return None
    start = spans[0][0]
    end, kept = _walk(slots, run, spans, start)
    return start, end, kept


def _walk(slots: str, run: str, spans: list[_Span], start: int) -> tuple[int, bool]:
    """Read ``run`` from ``start``, each slot reading a character whenever the
    slots after it can still finish from there. Returns the end offset and
    whether a hyphen slot read a marker."""
    offset = start
    kept = False
    for index, kind in enumerate(slots):
        low, high = spans[index + 1]
        if (
            offset < len(run)
            and (kind != _JOIN or run[offset] == _MARK)
            and low <= offset + 1 <= high
        ):
            kept = kept or (kind != _JOIN and run[offset] == _MARK)
            offset += 1
    return offset, kept


def _readable_starts(slots: str, run: str, *, whole: bool) -> list[_Span] | None:
    """Per slot index ``i``, the offsets into ``run`` from which ``slots[i:]``
    can finish a reading, as an inclusive span, or None when ``slots`` has no
    reading of ``run`` at all.

    The offsets always form one span: a hyphen slot shifts it down by one, an
    optional hyphen slot widens it by one, and a joiner widens it by one when
    a marker sits just before it.
    """
    length = len(run)
    low, high = (length, length) if whole else (0, length)
    spans: list[_Span] = [(low, high)]
    for kind in reversed(slots):
        if kind == _HYPHEN:
            if high == 0:
                return None
            low, high = max(low - 1, 0), high - 1
        elif kind == _OPTIONAL_HYPHEN:
            low = max(low - 1, 0)
        elif low > 0 and run[low - 1] == _MARK:
            low -= 1
        spans.append((low, high))
    spans.reverse()
    return spans


@dataclass(frozen=True)
class PreparedQuote:
    """A quote normalised once, for searching many sources.

    ``joined`` and ``kept`` are the quote with every line-break hyphen joined
    or kept, useful as a stable key for the quote.
    """

    joined: str
    kept: str
    pattern: _QuotePattern

    @property
    def empty(self) -> bool:
        return not self.joined


def prepare_quote(quote: str) -> PreparedQuote:
    marked = _normalize(quote, _MARK).text
    return PreparedQuote(
        joined=marked.replace(_MARK, ""),
        kept=marked.replace(_MARK, "-"),
        pattern=_QuotePattern.compile(marked),
    )


def _continues(text: str, inside: int, outside: int, step: int) -> bool:
    """Whether ``text[outside]`` carries on the word or number ``text[inside]`` is part of."""
    if not 0 <= outside < len(text):
        return False
    if not text[inside].isalnum():
        return False
    beside = text[outside]
    if beside == _MARK:
        # A line-break hyphen is between two letters by construction.
        return True
    if beside.isalnum():
        return True
    if not text[inside].isdigit():
        return False
    if step < 0 and beside in _NUMBER_SIGNS:
        return True
    beyond = outside + step
    return beside in _NUMBER_JOINERS and 0 <= beyond < len(text) and text[beyond].isdigit()


def _on_word_boundaries(text: str, start: int, end: int) -> bool:
    return not _continues(text, start, start - 1, -1) and not _continues(text, end - 1, end, 1)


class QuoteSearcher:
    """A source text prepared for repeated quote searches.

    The source is normalised once, so searching many quotes in one long text
    costs one normalisation, not one per quote.
    """

    def __init__(self, source: str) -> None:
        self.source = source
        self._marked: NormalizedText | None = None
        self._projection: _Projection | None = None
        self._has_line_break_hyphen = False

    def _form(self) -> NormalizedText:
        if self._marked is None:
            self._marked = _normalize(self.source, _MARK)
            self._has_line_break_hyphen = _MARK in self._marked.text
        return self._marked

    def _projected(self) -> _Projection:
        if self._projection is None:
            self._projection = _Projection.of(self._form().text)
        return self._projection

    def find(self, quote: str | PreparedQuote) -> QuoteMatch | None:
        """First normalised verbatim occurrence of ``quote`` on word boundaries.

        Returns source ``[start, end)`` offsets, or None when the quote is
        empty after normalisation or does not occur.
        """
        prepared = quote if isinstance(quote, PreparedQuote) else prepare_quote(quote)
        if prepared.empty:
            return None
        form = self._form()
        if prepared.joined == prepared.kept and not self._has_line_break_hyphen:
            # Neither side has a line-break hyphen, so the quote can only
            # match as it is, and a plain substring search finds it faster
            # than the pattern does.
            span = _find_literal(form.text, prepared.joined)
            hyphenation: Hyphenation = "joined"
        else:
            span, hyphenation = _find_pattern(form.text, self._projected(), prepared.pattern)
        if span is None:
            return None
        source_start, source_end = form.source_span(*span)
        return QuoteMatch(start=source_start, end=source_end, hyphenation=hyphenation)


def _find_literal(text: str, needle: str) -> tuple[int, int] | None:
    """The first occurrence of ``needle`` in ``text`` on word boundaries."""
    start = text.find(needle)
    while start >= 0 and not _on_word_boundaries(text, start, start + len(needle)):
        start = text.find(needle, start + 1)
    return None if start < 0 else (start, start + len(needle))


def _find_pattern(
    text: str, projection: _Projection, pattern: _QuotePattern
) -> tuple[tuple[int, int] | None, Hyphenation]:
    """The first match of ``pattern`` in ``text`` on word boundaries, and
    whether it read any line-break hyphen as a hyphen."""
    position = 0
    while True:
        found = pattern.search(text, projection, position)
        if found is None:
            return None, "joined"
        start, end, kept = found
        if _on_word_boundaries(text, start, end):
            return (start, end), "kept" if kept else "joined"
        position = start + 1


def find_quote(source: str, quote: str) -> QuoteMatch | None:
    """One-off :meth:`QuoteSearcher.find`."""
    return QuoteSearcher(source).find(quote)


__all__ = [
    "Hyphenation",
    "NormalizedText",
    "PreparedQuote",
    "QuoteMatch",
    "QuoteSearcher",
    "find_quote",
    "normalize_quote_text",
    "prepare_quote",
]
