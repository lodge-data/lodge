"""The parsed form both accepted patch formats reduce to.

``source_patch`` parses the apply_patch envelope and ``unified_diff`` parses a
standard unified diff into these same operations, so one applier decides what a
patch does to the source tree whichever format the author wrote.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from backend.models.workspaces.app_contracts import validate_source_path


class SourcePatchError(ValueError):
    """The patch is malformed or does not apply to the current source tree."""


@dataclass
class Chunk:
    """One hunk: context hints plus the lines it replaces.

    ``line_hint`` is set only for unified diffs. Context still locates the
    hunk; the 1-based line number from the ``@@ -N`` header only breaks ties
    between several equally good matches. ``optional_contexts`` marks hints taken from
    the text after a unified-diff ``@@`` header, which git derives
    heuristically, so a hint that is not found is skipped rather than fatal.
    ``final_newline`` records a ``\\ No newline at end of file`` decision.
    """

    contexts: list[str] = field(default_factory=list)
    old_lines: list[str] = field(default_factory=list)
    new_lines: list[str] = field(default_factory=list)
    is_end_of_file: bool = False
    line_hint: int | None = None
    optional_contexts: bool = False
    final_newline: bool | None = None

    def is_empty(self) -> bool:
        return not self.old_lines and not self.new_lines


@dataclass(frozen=True)
class Operation:
    kind: str
    path: str
    move_to: str | None = None
    added: tuple[str, ...] = ()
    chunks: tuple[Chunk, ...] = ()
    added_final_newline: bool = True


def header_path(raw: str) -> str:
    """Validate a header path exactly as ``update_files`` would.

    Reusing the shared validator keeps the write paths from disagreeing about
    what counts as a legal path for the same workspace. Only the surrounding
    whitespace of the header line is ours to strip.
    """

    try:
        return validate_source_path(raw.strip())
    except ValueError as exc:
        raise SourcePatchError(str(exc)) from exc


__all__ = ["Chunk", "Operation", "SourcePatchError", "header_path"]
