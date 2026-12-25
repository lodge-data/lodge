"""Line-based three-way merge of one text, as ``git merge-file`` does it.

The base is the common ancestor, ``ours`` the installer's current text and
``theirs`` the template's new text. Regions where both sides still match the
base are kept. Between them, a region only one side changed takes that side,
a region both sides changed identically takes the change, and a region both
changed differently is a conflict, written with the usual markers::

    <<<<<<< yours
    ...the installer's lines...
    =======
    ...the template's lines...
    >>>>>>> template v3
"""

from __future__ import annotations

from dataclasses import dataclass
from difflib import SequenceMatcher

from backend.modules.app_workspaces.source_diff import split_lines_keepends

OURS_MARKER = "<<<<<<< yours"
SEPARATOR = "======="


def theirs_marker(label: str) -> str:
    return f">>>>>>> {label}"


@dataclass(frozen=True)
class TextMerge:
    text: str
    conflicts: int


def merge_text(base: str, ours: str, theirs: str, *, theirs_label: str) -> TextMerge:
    """Merge ``ours`` and ``theirs`` against ``base``; ``conflicts`` counts conflict regions."""
    base_lines = split_lines_keepends(base)
    our_lines = split_lines_keepends(ours)
    their_lines = split_lines_keepends(theirs)
    out: list[str] = []
    conflicts = 0
    at_base = at_ours = at_theirs = 0
    for base_start, base_end, ours_start, ours_end, theirs_start, theirs_end in _sync_regions(
        base_lines, our_lines, their_lines
    ):
        base_chunk = base_lines[at_base:base_start]
        our_chunk = our_lines[at_ours:ours_start]
        their_chunk = their_lines[at_theirs:theirs_start]
        if our_chunk or their_chunk or base_chunk:
            if our_chunk == their_chunk or their_chunk == base_chunk:
                out.extend(our_chunk)
            elif our_chunk == base_chunk:
                out.extend(their_chunk)
            else:
                conflicts += 1
                out.extend(_conflict(our_chunk, their_chunk, theirs_label))
        out.extend(base_lines[base_start:base_end])
        at_base, at_ours, at_theirs = base_end, ours_end, theirs_end
    return TextMerge("".join(out), conflicts)


def _conflict(ours: list[str], theirs: list[str], label: str) -> list[str]:
    return [
        OURS_MARKER + "\n",
        *_terminated(ours),
        SEPARATOR + "\n",
        *_terminated(theirs),
        theirs_marker(label) + "\n",
    ]


def _terminated(lines: list[str]) -> list[str]:
    """``lines`` with a final newline, so the marker after them starts its own line."""
    if lines and not lines[-1].endswith("\n"):
        return [*lines[:-1], lines[-1] + "\n"]
    return lines


Region = tuple[int, int, int, int, int, int]


def _sync_regions(base: list[str], ours: list[str], theirs: list[str]) -> list[Region]:
    """Base ranges both sides match unchanged, each with where it sits in both sides.

    Ends with an empty region at the end of all three, so the merge emits the
    trailing unstable region.
    """
    our_matches = SequenceMatcher(None, base, ours, autojunk=False).get_matching_blocks()
    their_matches = SequenceMatcher(None, base, theirs, autojunk=False).get_matching_blocks()
    regions: list[Region] = []
    i = j = 0
    while i < len(our_matches) and j < len(their_matches):
        our_base, our_at, our_len = our_matches[i]
        their_base, their_at, their_len = their_matches[j]
        start = max(our_base, their_base)
        end = min(our_base + our_len, their_base + their_len)
        if start < end:
            regions.append(
                (
                    start,
                    end,
                    our_at + (start - our_base),
                    our_at + (end - our_base),
                    their_at + (start - their_base),
                    their_at + (end - their_base),
                )
            )
        if our_base + our_len < their_base + their_len:
            i += 1
        else:
            j += 1
    regions.append((len(base), len(base), len(ours), len(ours), len(theirs), len(theirs)))
    return regions
