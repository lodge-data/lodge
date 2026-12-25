"""Standard unified diffs (``git diff``, ``diff -u``) for app workspace files.

Models write unified diffs far more naturally than any bespoke grammar, so the
``patch`` field accepts them and this module reduces one to the same operations
the apply_patch envelope produces:

* ``--- /dev/null`` adds the ``+++`` file from its ``+`` lines;
* ``+++ /dev/null`` deletes the ``---`` file;
* anything else updates the file, with ``' '``/``'-'``/``'+'`` lines mapped
  directly onto hunk lines. A ``diff --git`` section whose two paths differ (or
  that carries ``rename from``/``rename to``) also moves the file.

Hunks are located by their context, exactly like the envelope, because model
written line numbers are routinely wrong. The ``@@ -N`` line number only breaks
ties when the same context appears more than once; without one, context that
matches several places is refused as ambiguous, as it is for the envelope.
"""

from __future__ import annotations

import codecs
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

from backend.modules.app_workspaces.patch_operations import (
    Chunk,
    Operation,
    SourcePatchError,
    header_path,
)

DEV_NULL = "/dev/null"
_GIT_HEADER = "diff --git "
# Bounded digit runs: no source file has a billion lines, and an unbounded run
# would reach int()'s digit limit on hostile input.
_NUMBERED_HUNK = re.compile(r"^@@+ -(\d{1,9})(?:,(\d{1,9}))? \+(\d{1,9})(?:,(\d{1,9}))? @@+(.*)$")
# Extended header lines git writes between ``diff --git`` and the hunks. They
# carry nothing the operations need beyond what is read explicitly below.
_IGNORED_GIT_HEADERS = (
    "index ",
    "old mode ",
    "new mode ",
    "similarity index ",
    "dissimilarity index ",
)


@dataclass
class _Section:
    """Everything one file's part of the diff said, before paths are resolved."""

    line: int
    git_header: str | None = None
    old_name: str | None = None
    new_name: str | None = None
    rename_from: str | None = None
    rename_to: str | None = None
    new_file: bool = False
    deleted_file: bool = False
    chunks: list[Chunk] = field(default_factory=list)

    @property
    def has_file_headers(self) -> bool:
        return self.old_name is not None


def parse_unified_diff(lines: Sequence[str], files: Mapping[str, str]) -> tuple[Operation, ...]:
    """Reduce a unified diff to operations against ``files`` (which is not mutated)."""

    sections = _sections(lines)
    if not sections:
        raise SourcePatchError(
            "the patch is neither a unified diff ('--- a/<path>' and '+++ b/<path>' headers "
            "followed by '@@' hunks) nor an apply_patch envelope (first line "
            "'*** Begin Patch')"
        )
    operations = [op for op in (_operation(section, files) for section in sections) if op]
    if not operations:
        raise SourcePatchError("the unified diff contains no file changes")
    return tuple(operations)


def _sections(lines: Sequence[str]) -> list[_Section]:
    sections: list[_Section] = []
    current: _Section | None = None
    index = 0
    while index < len(lines):
        line = lines[index]
        if line.startswith(_GIT_HEADER):
            current = _Section(line=index + 1, git_header=line[len(_GIT_HEADER) :].strip())
            sections.append(current)
            index += 1
            continue
        if _is_file_header_pair(lines, index):
            if current is None or current.has_file_headers or current.chunks:
                current = _Section(line=index + 1)
                sections.append(current)
            current.old_name = _header_name(line[4:])
            current.new_name = _header_name(lines[index + 1][4:])
            index += 2
            continue
        if line.startswith("@@"):
            if current is None or not current.has_file_headers:
                raise SourcePatchError(
                    f"hunk header on patch line {index + 1} is not preceded by "
                    f"'--- <path>' and '+++ <path>' file headers: {line!r}"
                )
            chunk, index = _hunk(lines, index, _label(current))
            current.chunks.append(chunk)
            continue
        if current is not None and current.git_header is not None and not current.chunks:
            if _git_extended_header(current, line, index):
                index += 1
                continue
        if line.startswith(("+", "-", " ")) and current is not None and current.chunks:
            raise SourcePatchError(
                f"patch line {index + 1} sits outside any hunk: {line!r}. Start each hunk "
                "with an '@@ -old,count +new,count @@' header"
            )
        # Text around the diff itself (a commit message, an ``Index:`` banner,
        # blank separators) carries no change.
        index += 1
    return sections


def _label(section: _Section) -> str:
    """The path to name in a hunk error, as the author would recognise it."""

    if section.new_name is not None and section.new_name != DEV_NULL:
        return _strip_prefix(section.new_name, "b/")
    return _strip_prefix(section.old_name or "", "a/")


def _git_extended_header(section: _Section, line: str, index: int) -> bool:
    if line.startswith("new file mode"):
        section.new_file = True
    elif line.startswith("deleted file mode"):
        section.deleted_file = True
    elif line.startswith("rename from "):
        section.rename_from = _unquote(line.removeprefix("rename from ").strip())
    elif line.startswith("rename to "):
        section.rename_to = _unquote(line.removeprefix("rename to ").strip())
    elif line.startswith(("copy from ", "copy to ")):
        raise SourcePatchError(
            f"patch line {index + 1}: file copies are not supported; add the new file instead"
        )
    elif line.startswith(("Binary files ", "GIT binary patch")):
        raise SourcePatchError(
            f"patch line {index + 1}: binary diffs are not supported; app sources are text"
        )
    elif not line.startswith(_IGNORED_GIT_HEADERS):
        return False
    return True


def _hunk(lines: Sequence[str], index: int, label: str) -> tuple[Chunk, int]:
    header = lines[index].rstrip()
    numbered = _NUMBERED_HUNK.match(header)
    chunk = Chunk(optional_contexts=True)
    old_start: int | None = None
    old_remaining: int | None = None
    new_remaining: int | None = None
    if numbered:
        old_start = int(numbered.group(1))
        old_remaining = int(numbered.group(2)) if numbered.group(2) is not None else 1
        new_remaining = int(numbered.group(4)) if numbered.group(4) is not None else 1
        # A zero-length old side names the line the insertion follows.
        chunk.line_hint = old_start if old_remaining else old_start + 1
        section_text = numbered.group(5).strip()
    else:
        section_text = header.strip("@").strip()
    if section_text:
        chunk.contexts.append(section_text)

    index += 1
    old_no_newline = new_no_newline = False
    previous = ""
    while index < len(lines):
        raw = lines[index]
        if raw.startswith(("@@", _GIT_HEADER)) or _is_file_header_pair(lines, index):
            break
        if raw.startswith("\\"):
            # "\ No newline at end of file" qualifies the line before it.
            old_no_newline = old_no_newline or previous in {" ", "-"}
            new_no_newline = new_no_newline or previous in {" ", "+"}
            index += 1
            continue
        if not raw or raw[0] == " ":
            # An empty line is a blank context line whose leading space an
            # editor stripped.
            chunk.old_lines.append(raw[1:])
            chunk.new_lines.append(raw[1:])
            previous = " "
        elif raw[0] == "-":
            chunk.old_lines.append(raw[1:])
            previous = "-"
        elif raw[0] == "+":
            chunk.new_lines.append(raw[1:])
            previous = "+"
        elif _counts_satisfied(chunk, old_remaining, new_remaining):
            break
        else:
            raise SourcePatchError(
                f"invalid hunk line for {label} (patch line {index + 1}): {raw!r}. Every line "
                "inside a hunk must start with ' ' (context), '-' (removed), or '+' (added)"
            )
        index += 1
    _drop_trailing_separators(lines, index, chunk)
    if chunk.is_empty():
        raise SourcePatchError(f"empty hunk for {label}: {header!r}")
    if new_no_newline:
        chunk.final_newline = False
    elif old_no_newline:
        chunk.final_newline = True
    elif old_start == 0 and old_remaining == 0:
        # Filling an empty file: diff output ends every line with a newline
        # unless a marker says otherwise.
        chunk.final_newline = True
    return chunk, index


def _counts_satisfied(chunk: Chunk, old_count: int | None, new_count: int | None) -> bool:
    return (
        old_count is not None
        and len(chunk.old_lines) >= old_count
        and len(chunk.new_lines) >= (new_count or 0)
    )


def _drop_trailing_separators(lines: Sequence[str], end: int, chunk: Chunk) -> None:
    """Blank lines between one file's diff and the next are separators, not context."""

    position = end - 1
    while position >= 0 and lines[position] == "" and chunk.old_lines and chunk.new_lines:
        if chunk.old_lines[-1] != "" or chunk.new_lines[-1] != "":
            break
        chunk.old_lines.pop()
        chunk.new_lines.pop()
        position -= 1


def _operation(section: _Section, files: Mapping[str, str]) -> Operation | None:
    old_name, new_name, prefixed = _section_names(section)
    old_prefix, new_prefix = ("a/", "b/") if prefixed else ("", "")
    if section.new_file or old_name == DEV_NULL:
        if new_name is None or new_name == DEV_NULL:
            raise SourcePatchError(f"patch line {section.line}: an added file needs a path")
        return _add(_resolve(new_name, new_prefix, files, existing=False), section.chunks)
    if section.deleted_file or new_name == DEV_NULL:
        if old_name is None or old_name == DEV_NULL:
            raise SourcePatchError(f"patch line {section.line}: a deleted file needs a path")
        path = _resolve(old_name, old_prefix, files, existing=True)
        if any(chunk.new_lines for chunk in section.chunks):
            raise SourcePatchError(f"a diff that deletes {path} cannot add lines to it")
        return Operation(kind="delete", path=path)
    if old_name is None or new_name is None:
        raise SourcePatchError(
            f"patch line {section.line}: cannot tell which file this diff changes"
        )

    move_to: str | None = None
    if section.git_header is None:
        # Plain ``diff -u`` names are free-form (``App.tsx.orig`` against
        # ``App.tsx``) and cannot express a rename, so this updates whichever
        # named file exists.
        existing = _existing(new_name, new_prefix, files) or _existing(old_name, old_prefix, files)
        if existing is None:
            raise SourcePatchError(f"file not found: {_strip_prefix(new_name, new_prefix)}")
        path = existing
    else:
        path = _resolve(old_name, old_prefix, files, existing=True)
        if _strip_prefix(old_name, old_prefix) != _strip_prefix(new_name, new_prefix):
            move_to = _resolve(new_name, new_prefix, files, existing=False)
    if not section.chunks and move_to is None:
        # A mode-only change has nothing to apply to a text tree.
        return None
    return Operation(kind="update", path=path, move_to=move_to, chunks=tuple(section.chunks))


def _add(path: str, chunks: Sequence[Chunk]) -> Operation:
    added: list[str] = []
    final_newline = True
    for chunk in chunks:
        if chunk.old_lines:
            raise SourcePatchError(
                f"a diff that adds {path} (from /dev/null) may only contain '+' lines; "
                f"found {chunk.old_lines[0]!r}"
            )
        added.extend(chunk.new_lines)
        if chunk.final_newline is False:
            final_newline = False
    return Operation(kind="add", path=path, added=tuple(added), added_final_newline=final_newline)


def _section_names(section: _Section) -> tuple[str | None, str | None, bool]:
    """The old and new names, and whether they may carry git's a/ b/ prefixes."""

    if section.rename_from is not None and section.rename_to is not None:
        # ``rename from``/``rename to`` carry bare paths.
        return section.rename_from, section.rename_to, False
    if section.has_file_headers:
        return section.old_name, section.new_name, True
    if section.git_header is None:
        return None, None, False
    both = _git_header_path(section.git_header)
    if both is None:
        raise SourcePatchError(
            f"patch line {section.line}: cannot read the paths in {section.git_header!r}; "
            "include '--- a/<path>' and '+++ b/<path>' headers"
        )
    return both, both, True


def _git_header_path(header: str) -> str | None:
    """The single path of ``a/P b/P`` (or ``P P`` from ``--no-prefix``)."""

    for prefix_a, prefix_b in (("a/", " b/"), ("", " ")):
        length = (len(header) - len(prefix_a) - len(prefix_b)) // 2
        if length <= 0:
            continue
        path = header[len(prefix_a) : len(prefix_a) + length]
        if header == f"{prefix_a}{path}{prefix_b}{path}":
            return f"{prefix_a}{path}"
    return None


def _resolve(name: str, prefix: str, files: Mapping[str, str], *, existing: bool) -> str:
    """Strip git's ``a/``/``b/`` prefix unless the prefixed path is the real file."""

    found = _existing(name, prefix, files) if existing else None
    return found or header_path(_strip_prefix(name, prefix))


def _existing(name: str, prefix: str, files: Mapping[str, str]) -> str | None:
    for candidate in (_strip_prefix(name, prefix), name):
        if candidate in files:
            return header_path(candidate)
    return None


def _strip_prefix(name: str, prefix: str) -> str:
    return name[len(prefix) :] if name.startswith(prefix) else name


def _header_name(raw: str) -> str:
    """The path of a ``---``/``+++`` line, without diff's tab-separated timestamp."""

    return _unquote(raw.split("\t", 1)[0].strip())


def _unquote(name: str) -> str:
    """Decode git's C-style quoting (``"a/caf\\303\\251.ts"``) of unusual paths."""

    if len(name) < 2 or not (name.startswith('"') and name.endswith('"')):
        return name
    try:
        return codecs.escape_decode(name[1:-1].encode("utf-8"))[0].decode("utf-8")
    except (UnicodeDecodeError, ValueError) as exc:
        raise SourcePatchError(f"cannot decode the quoted path {name}") from exc


def _is_file_header_pair(lines: Sequence[str], index: int) -> bool:
    """``--- x`` then ``+++ y``, followed by a hunk, another file, or the end.

    The lookahead keeps a removed line that happens to read ``-- x`` followed by
    an added ``++ y`` from being taken for the next file's headers.
    """

    if index + 1 >= len(lines):
        return False
    if not (lines[index].startswith("--- ") and lines[index + 1].startswith("+++ ")):
        return False
    following = lines[index + 2] if index + 2 < len(lines) else None
    return (
        following is None
        or following.startswith(("@@", _GIT_HEADER, "--- "))
        or not following.strip()
    )


__all__ = ["parse_unified_diff"]
