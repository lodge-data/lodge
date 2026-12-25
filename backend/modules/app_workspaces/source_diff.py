"""Per-file diffs of an app workspace edit, for the operator to read.

The agent applies a patch and the chat said only that a write happened, so the
one question an operator actually has -- what changed -- was answerable only by
opening the workspace and comparing by eye.

This produces the structured form the UI renders: files, hunks, and lines that
already know their own numbers, rather than a blob of unified-diff text the
client would have to re-parse. It is display data. It rides to the browser on
the UI half of the tool result and is deliberately kept out of the model's
copy, which gets a one-line summary instead: the agent wrote the patch, and
paying to re-read its own diff on every subsequent turn buys nothing.
"""

from __future__ import annotations

import difflib
from dataclasses import dataclass, field
from typing import Any, Literal

# Ceilings for one edit's rendering. Generous, because an app patch is small by
# construction: the agent edits a handful of files and the source contract caps
# each one. These exist so a pathological rewrite degrades into a stated
# preview rather than a conversation record nobody can open.
MAX_FILES = 40
MAX_LINES = 800
# A file with no newlines for this long is minified or generated. Diffing it
# line-wise produces two enormous single lines that render as a wall, so it is
# reported as changed with its counts and no body.
MAX_LINE_CHARS = 2_000

LineKind = Literal["context", "add", "remove"]
FileStatus = Literal["added", "removed", "modified"]

# Lines of unchanged code kept around each change, matching git's default.
CONTEXT_LINES = 3


@dataclass
class DiffLine:
    kind: LineKind
    text: str
    old_line: int | None
    new_line: int | None

    def as_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "text": self.text,
            "old": self.old_line,
            "new": self.new_line,
        }


@dataclass
class DiffHunk:
    old_start: int
    new_start: int
    lines: list[DiffLine] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "old_start": self.old_start,
            "new_start": self.new_start,
            "lines": [line.as_dict() for line in self.lines],
        }


@dataclass
class FileDiff:
    path: str
    status: FileStatus
    added: int
    removed: int
    hunks: list[DiffHunk] = field(default_factory=list)
    # Set when the body is withheld rather than shown, with the reason. The
    # counts above stay true either way, so "what changed" is never lost even
    # when "how it changed" is not rendered.
    body_omitted: str | None = None

    def as_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "path": self.path,
            "status": self.status,
            "added": self.added,
            "removed": self.removed,
            "hunks": [hunk.as_dict() for hunk in self.hunks],
        }
        if self.body_omitted:
            payload["body_omitted"] = self.body_omitted
        return payload


def split_lines_keepends(text: str) -> list[str]:
    """``split_lines`` that keeps each line's newline, so the lines join back to ``text``."""
    lines = [line + "\n" for line in text.split("\n")]
    lines[-1] = lines[-1][:-1]
    if lines[-1] == "":
        lines.pop()
    return lines


def split_lines(text: str) -> list[str]:
    """Split on newlines only, without inventing a trailing empty line.

    Not ``splitlines()``: that also breaks on form feed, ``\\x0b``, ``\\u2028``
    and friends, any of which is legal inside a JavaScript string literal. A
    file containing one would have every line below it numbered one off from
    what the editor shows, which is worse than useless in a diff.

    The trailing element is dropped because ``"a\\n".split("\\n")`` is
    ``["a", ""]``; keeping it would show every file gaining a blank last line
    the moment anything else about it changed.
    """

    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    return lines


def _is_unreadable(before: str, after: str) -> bool:
    for text in (before, after):
        # A file shorter than the ceiling cannot contain a line longer than it,
        # so the common case never splits into lines at all.
        if len(text) <= MAX_LINE_CHARS:
            continue
        for line in split_lines(text):
            if len(line) > MAX_LINE_CHARS:
                return True
    return False


def _hunks(before: str, after: str, budget: int) -> tuple[list[DiffHunk], int, int, bool, int]:
    """Build hunks for one file, spending at most ``budget`` rendered lines.

    Grouping is ``difflib``'s, not ours. ``get_grouped_opcodes`` is what
    ``unified_diff`` uses to decide where one hunk ends and the next begins,
    and it merges two changes whose gap is small enough that their context
    windows would overlap. Deciding that by hand meant taking trailing context
    and leading context out of the same run of unchanged lines, so a gap of
    four to six lines rendered those lines twice with a "code skipped here"
    marker between them -- a diff that shows an operator code their file does
    not contain.
    """

    old_lines = split_lines(before)
    new_lines = split_lines(after)
    matcher = difflib.SequenceMatcher(a=old_lines, b=new_lines, autojunk=False)

    hunks: list[DiffHunk] = []
    added = 0
    removed = 0
    spent = 0
    truncated = False

    for group in matcher.get_grouped_opcodes(CONTEXT_LINES):
        hunk = DiffHunk(old_start=group[0][1] + 1, new_start=group[0][3] + 1)
        for tag, i1, i2, j1, j2 in group:
            if tag == "equal":
                for offset in range(i2 - i1):
                    if truncated or spent >= budget:
                        truncated = True
                        break
                    hunk.lines.append(
                        DiffLine(
                            "context",
                            old_lines[i1 + offset],
                            i1 + offset + 1,
                            j1 + offset + 1,
                        )
                    )
                    spent += 1
                continue

            removed += i2 - i1
            added += j2 - j1
            # A replacement is emitted whole or not at all. Spending the last
            # of the budget between a removal and the addition that replaced
            # it would render an edit as a deletion, which is not a smaller
            # truth -- it is a different one.
            required = (i2 - i1) + (j2 - j1)
            if truncated or spent + required > budget:
                truncated = True
                continue
            for index in range(i1, i2):
                hunk.lines.append(DiffLine("remove", old_lines[index], index + 1, None))
            for index in range(j1, j2):
                hunk.lines.append(DiffLine("add", new_lines[index], None, index + 1))
            spent += required

        # A hunk whose changes were all withheld is context around nothing.
        # Emitting it would draw a boundary marker over unremarkable code.
        if any(line.kind != "context" for line in hunk.lines):
            hunks.append(hunk)

    return hunks, added, removed, truncated, spent


def diff_source_trees(
    before: dict[str, str],
    after: dict[str, str],
    *,
    max_files: int = MAX_FILES,
    max_lines: int = MAX_LINES,
) -> dict[str, Any]:
    """Diff two source trees into the shape the chat renders.

    Only paths whose content actually differs appear. A workspace write always
    sends the whole tree, so comparing the trees -- rather than trusting the
    caller to say what it touched -- is what keeps the rendering honest when a
    patch claims more or fewer files than it changed.
    """

    paths = sorted(set(before) | set(after))
    files: list[FileDiff] = []
    total_added = 0
    total_removed = 0
    spent = 0
    files_omitted = 0
    any_truncated = False

    for path in paths:
        old = before.get(path)
        new = after.get(path)
        if old == new:
            continue
        if old is None:
            status: FileStatus = "added"
        elif new is None:
            status = "removed"
        else:
            status = "modified"

        if len(files) >= max_files:
            files_omitted += 1
            # Counted but not rendered: the totals below stay true.
            added, removed = _counts(old or "", new or "")
            total_added += added
            total_removed += removed
            continue

        if _is_unreadable(old or "", new or ""):
            added, removed = _counts(old or "", new or "")
            total_added += added
            total_removed += removed
            files.append(
                FileDiff(
                    path=path,
                    status=status,
                    added=added,
                    removed=removed,
                    body_omitted="This file has no line structure to diff.",
                )
            )
            continue

        hunks, added, removed, truncated, rendered = _hunks(old or "", new or "", max_lines - spent)
        spent += rendered
        total_added += added
        total_removed += removed
        any_truncated = any_truncated or truncated
        if truncated:
            note = "Shown in part; open the workspace for the rest."
        elif not hunks:
            # The contents differ but no line does: the change is confined to
            # line endings or the trailing newline. Saying so beats an empty
            # panel under a file the header just called changed.
            note = "Only line endings or the trailing newline changed."
        else:
            note = None
        files.append(
            FileDiff(
                path=path,
                status=status,
                added=added,
                removed=removed,
                hunks=hunks,
                body_omitted=note,
            )
        )

    payload: dict[str, Any] = {
        "files": [item.as_dict() for item in files],
        "file_count": len(files) + files_omitted,
        "added": total_added,
        "removed": total_removed,
    }
    if files_omitted:
        payload["files_omitted"] = files_omitted
    if any_truncated:
        payload["truncated"] = True
    return payload


def _counts(before: str, after: str) -> tuple[int, int]:
    """Added and removed line counts for a file whose body is not rendered.

    Runs the same pass as ``_hunks`` with no budget, so the counts a withheld
    file reports are produced by the code that produces every other file's --
    a second tally written separately is a second thing to keep in agreement
    with what the operator is shown.
    """

    _, added, removed, _, _ = _hunks(before, after, 0)
    return added, removed


def summarize_diff(diff: dict[str, Any]) -> str:
    """One line for the model. It wrote the patch; this only confirms landing."""

    files = diff.get("file_count") or 0
    if not files:
        return "No file contents changed."
    noun = "file" if files == 1 else "files"
    return (
        f"{files} {noun} changed, {diff.get('added', 0)} insertions(+), "
        f"{diff.get('removed', 0)} deletions(-)"
    )


__all__ = [
    "CONTEXT_LINES",
    "MAX_FILES",
    "MAX_LINES",
    "FileDiff",
    "diff_source_trees",
    "summarize_diff",
]
