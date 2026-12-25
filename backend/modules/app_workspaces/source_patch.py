"""Changed-lines edits of app workspace text files.

The ``patch`` field accepts two formats, reduced to one set of operations and
applied by one implementation:

* a standard unified diff (``git diff``, ``diff -u``), parsed by
  ``unified_diff``. This is the default and what models write naturally;
* the Codex ``apply_patch`` envelope (``*** Begin Patch``), whose grammar and
  matching semantics are ported from ``codex-rs/apply-patch`` so a patch an
  agent would write against a real filesystem applies unchanged here.

Two behaviours matter most for real source trees:

* a blank line inside a hunk is an empty *context* line, not a syntax error;
* context is located by falling through progressively looser comparisons
  (exact, ignore trailing space, ignore surrounding space, normalize Unicode
  punctuation) rather than demanding a byte-exact block.

Patches remain atomic: a single failing hunk aborts the whole patch and the
caller's mapping is never mutated. ``source_changes`` adds the accepted formats
to every refusal, so the author can correct the patch instead of resending
whole files.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping

from backend.models.workspaces.app_contracts import REQUIRED_ENTRY_PATH
from backend.modules.app_workspaces.hunk_matching import apply_chunks
from backend.modules.app_workspaces.patch_operations import (
    Chunk,
    Operation,
    SourcePatchError,
    header_path,
)
from backend.modules.app_workspaces.unified_diff import parse_unified_diff

BEGIN_PATCH_MARKER = "*** Begin Patch"
END_PATCH_MARKER = "*** End Patch"
ADD_FILE_MARKER = "*** Add File: "
DELETE_FILE_MARKER = "*** Delete File: "
UPDATE_FILE_MARKER = "*** Update File: "
MOVE_TO_MARKER = "*** Move to: "
EOF_MARKER = "*** End of File"
CONTEXT_MARKER = "@@ "
EMPTY_CONTEXT_MARKER = "@@"

_FILE_MARKERS = (ADD_FILE_MARKER, DELETE_FILE_MARKER, UPDATE_FILE_MARKER)


@dataclass(frozen=True)
class SourcePatchResult:
    files: dict[str, str]
    changed_paths: tuple[str, ...]


def apply_source_patch(files: Mapping[str, str], patch: str) -> SourcePatchResult:
    """Apply a unified diff or ``*** Begin Patch`` envelope without partial writes."""

    return _apply_operations(files, _parse_patch(patch, files))


def _apply_operations(
    files: Mapping[str, str], operations: tuple[Operation, ...]
) -> SourcePatchResult:
    updated = dict(files)
    changed: list[str] = []
    touched: set[str] = set()
    for operation in operations:
        targets = {operation.path}
        if operation.move_to is not None:
            targets.add(operation.move_to)
        duplicate = targets & touched
        if duplicate:
            raise SourcePatchError(f"patch touches a path more than once: {sorted(duplicate)[0]}")
        touched.update(targets)

        if operation.kind == "add":
            if operation.path in updated:
                raise SourcePatchError(f"cannot add existing file: {operation.path}")
            trailing = "\n" if operation.added and operation.added_final_newline else ""
            updated[operation.path] = "\n".join(operation.added) + trailing
            changed.append(operation.path)
            continue
        if operation.path not in updated:
            raise SourcePatchError(f"file not found: {operation.path}")
        if operation.kind == "delete":
            if operation.path == REQUIRED_ENTRY_PATH:
                raise SourcePatchError(f"cannot delete required entry file: {REQUIRED_ENTRY_PATH}")
            del updated[operation.path]
            changed.append(operation.path)
            continue

        content = apply_chunks(operation.path, updated[operation.path], operation.chunks)
        if operation.move_to is None:
            updated[operation.path] = content
            changed.append(operation.path)
            continue
        if operation.move_to in updated:
            raise SourcePatchError(f"move target already exists: {operation.move_to}")
        if operation.path == REQUIRED_ENTRY_PATH and operation.move_to != REQUIRED_ENTRY_PATH:
            raise SourcePatchError(f"cannot move required entry file: {REQUIRED_ENTRY_PATH}")
        del updated[operation.path]
        updated[operation.move_to] = content
        changed.extend((operation.path, operation.move_to))

    if REQUIRED_ENTRY_PATH not in updated:
        raise SourcePatchError(f"patch must preserve {REQUIRED_ENTRY_PATH}")
    return SourcePatchResult(files=updated, changed_paths=tuple(changed))


def _parse_patch(patch: str, files: Mapping[str, str]) -> tuple[Operation, ...]:
    lines = _unwrap(patch)
    if lines and lines[0].strip() == BEGIN_PATCH_MARKER:
        return _parse_envelope(_envelope_body(lines))
    return parse_unified_diff(lines, files)


def _unwrap(patch: str) -> list[str]:
    """Strip the code fence or heredoc models wrap around a patch."""

    if not isinstance(patch, str):
        raise SourcePatchError("patch must be text")
    # Newlines only: splitlines() also breaks on characters such as U+2028
    # that are legal inside a JavaScript string literal.
    lines = [line.removesuffix("\r") for line in patch.strip().split("\n")]
    # A fenced code block: ```patch ... ``` or bare ``` ... ```.
    if lines and lines[0].startswith("```"):
        closing = len(lines) - 1
        if closing > 0 and lines[closing].strip() == "```":
            lines = lines[1:closing]
        else:
            lines = lines[1:]
        while lines and not lines[0].strip():
            lines = lines[1:]
        while lines and not lines[-1].strip():
            lines = lines[:-1]
    # A heredoc, as apply_patch is invoked from a shell in Codex.
    if (
        len(lines) >= 4
        and lines[0].strip() in {"<<EOF", "<<'EOF'", '<<"EOF"'}
        and lines[-1].strip().endswith("EOF")
    ):
        lines = lines[1:-1]
    return lines


def _envelope_body(lines: list[str]) -> list[str]:
    if lines[-1].strip() != END_PATCH_MARKER:
        raise SourcePatchError(f"the last line of the patch must be {END_PATCH_MARKER!r}")
    return lines[1:-1]


def _parse_envelope(lines: list[str]) -> tuple[Operation, ...]:
    operations: list[Operation] = []
    index = 0
    while index < len(lines):
        line = lines[index]
        if not line.strip():
            index += 1
            continue
        header = line.rstrip()
        if header.startswith(ADD_FILE_MARKER):
            path = header_path(header.removeprefix(ADD_FILE_MARKER))
            index += 1
            added: list[str] = []
            while index < len(lines) and not _is_file_header(lines[index]):
                candidate = lines[index]
                if candidate.startswith("+"):
                    added.append(candidate[1:])
                elif not candidate.strip():
                    # A blank line in a new file's body needs no '+' to be
                    # unambiguous; requiring one only fails honest patches.
                    added.append("")
                else:
                    raise SourcePatchError(
                        f"added file lines must start with '+' ({path}, line {index + 2}): "
                        f"{candidate!r}"
                    )
                index += 1
            operations.append(Operation(kind="add", path=path, added=tuple(added)))
            continue
        if header.startswith(DELETE_FILE_MARKER):
            operations.append(
                Operation(kind="delete", path=header_path(header.removeprefix(DELETE_FILE_MARKER)))
            )
            index += 1
            continue
        if header.startswith(UPDATE_FILE_MARKER):
            path = header_path(header.removeprefix(UPDATE_FILE_MARKER))
            index += 1
            move_to: str | None = None
            if index < len(lines) and lines[index].rstrip().startswith(MOVE_TO_MARKER):
                move_to = header_path(lines[index].rstrip().removeprefix(MOVE_TO_MARKER))
                index += 1
            chunks, index = _parse_chunks(path, lines, index)
            if not chunks and move_to is None:
                raise SourcePatchError(f"update requires a hunk or move target: {path}")
            operations.append(
                Operation(kind="update", path=path, move_to=move_to, chunks=tuple(chunks))
            )
            continue
        raise SourcePatchError(f"unknown patch header on line {index + 2}: {line!r}")
    if not operations:
        raise SourcePatchError("patch contains no file operations")
    return tuple(operations)


def _parse_chunks(path: str, lines: list[str], index: int) -> tuple[list[Chunk], int]:
    chunks: list[Chunk] = []
    # '@@' markers describe the chunk that follows them, so they are held here
    # until a real hunk line arrives. Consecutive markers narrow the search one
    # step at a time and therefore accumulate.
    pending_contexts: list[str] = []
    # None means "the next hunk line opens a new chunk", which is the state a
    # '@@' marker puts us back into.
    chunk: Chunk | None = None
    while index < len(lines) and not _is_file_header(lines[index]):
        raw = lines[index]
        marker = raw.rstrip()
        if marker == EOF_MARKER:
            if chunk is None:
                raise SourcePatchError(f"'{EOF_MARKER}' must follow a hunk in {path}")
            chunk.is_end_of_file = True
            index += 1
            continue
        if marker == EMPTY_CONTEXT_MARKER or marker.startswith(CONTEXT_MARKER):
            hint = marker.removeprefix(EMPTY_CONTEXT_MARKER).strip().removesuffix("@@").strip()
            if hint:
                pending_contexts.append(hint)
            chunk = None
            index += 1
            continue
        if chunk is None:
            chunk = Chunk(contexts=pending_contexts)
            chunks.append(chunk)
            pending_contexts = []
        elif chunk.is_end_of_file:
            raise SourcePatchError(
                f"'{EOF_MARKER}' must be the last line of its hunk in {path} "
                f"(line {index + 2}): {raw!r}"
            )
        if not raw:
            chunk.old_lines.append("")
            chunk.new_lines.append("")
        elif raw.startswith(" "):
            chunk.old_lines.append(raw[1:])
            chunk.new_lines.append(raw[1:])
        elif raw.startswith("+"):
            chunk.new_lines.append(raw[1:])
        elif raw.startswith("-"):
            chunk.old_lines.append(raw[1:])
        else:
            raise SourcePatchError(
                f"invalid hunk line for {path} (line {index + 2}): {raw!r}. Every line must "
                "start with ' ' (context), '+' (added), or '-' (removed)"
            )
        index += 1
    if pending_contexts:
        raise SourcePatchError(f"'@@ {pending_contexts[-1]}' in {path} is not followed by a hunk")
    if any(chunk.is_empty() for chunk in chunks):
        raise SourcePatchError(f"empty update hunk for {path}")
    return chunks, index


def _is_file_header(line: str) -> bool:
    return line.rstrip().startswith(_FILE_MARKERS)


__all__ = ["SourcePatchError", "SourcePatchResult", "apply_source_patch"]
