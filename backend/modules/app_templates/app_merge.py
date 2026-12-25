"""Three-way merge of an installed app's source with a new template version.

The base is the app as Lodge last wrote it (``AppTemplateInstall.base_app``),
``ours`` the app as it is now, and ``theirs`` the new version's app with ids
remapped for this install. Per file:

- unchanged on both sides, or changed the same way: nothing to do
- changed only by the installer: kept
- changed only by the template (added, updated or removed): taken
- changed by both: merged line by line; overlapping changes are a conflict
- deleted by one side and changed by the other, or added by both with
  different text: a conflict

Package dependencies merge the same way per package. Explicit empty
directories merge as sets. A conflict is never resolved here: the installer
resolves each one (``resolve_app``) before anything is written.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

from backend.modules.app_templates.errors import AppTemplateError
from backend.modules.app_templates.text_merge import OURS_MARKER, SEPARATOR, merge_text

FileStatus = Literal["added", "updated", "merged", "removed", "conflict"]
#: Why a file conflicts.
ConflictKind = Literal["both_changed", "both_added", "you_deleted", "template_deleted"]
DependencyStatus = Literal["added", "updated", "removed", "conflict"]

#: Which side of a conflict the installer keeps.
Choice = Literal["yours", "template"]


@dataclass(frozen=True)
class FileChange:
    path: str
    status: FileStatus
    conflict: ConflictKind | None
    base: str | None
    ours: str | None
    theirs: str | None
    #: The text the update writes, ``None`` to delete the file. For a
    #: ``both_changed`` or ``both_added`` conflict, the text with conflict markers.
    result: str | None


@dataclass(frozen=True)
class DependencyChange:
    name: str
    status: DependencyStatus
    base: str | None
    ours: str | None
    theirs: str | None
    #: The version the update writes, ``None`` to remove the package. For a
    #: conflict, the installer's version until they choose.
    result: str | None


@dataclass(frozen=True)
class AppMerge:
    files: list[FileChange]
    dependencies: list[DependencyChange]
    source_directories: list[str]

    def file_conflicts(self) -> list[FileChange]:
        return [change for change in self.files if change.status == "conflict"]

    def dependency_conflicts(self) -> list[DependencyChange]:
        return [change for change in self.dependencies if change.status == "conflict"]


@dataclass(frozen=True)
class FileResolution:
    """The installer's answer for one conflicted file: its text, or ``None`` to delete it."""

    content: str | None


def merge_app(
    base: dict[str, Any], ours: dict[str, Any], theirs: dict[str, Any], *, theirs_label: str
) -> AppMerge:
    """Each side is ``{"source_files", "source_directories", "dependencies"}``."""
    base_files, our_files, their_files = (side["source_files"] for side in (base, ours, theirs))
    files = [
        change
        for path in sorted(set(base_files) | set(our_files) | set(their_files))
        if (
            change := _file_change(
                path,
                base_files.get(path),
                our_files.get(path),
                their_files.get(path),
                theirs_label,
            )
        )
        is not None
    ]
    base_deps, our_deps, their_deps = (side["dependencies"] for side in (base, ours, theirs))
    dependencies = [
        dependency
        for name in sorted(set(base_deps) | set(our_deps) | set(their_deps))
        if (
            dependency := _dependency_change(
                name, base_deps.get(name), our_deps.get(name), their_deps.get(name)
            )
        )
        is not None
    ]
    base_dirs, our_dirs, their_dirs = (
        set(side["source_directories"]) for side in (base, ours, theirs)
    )
    directories = sorted((our_dirs - (base_dirs - their_dirs)) | (their_dirs - base_dirs))
    return AppMerge(files, dependencies, directories)


def _file_change(
    path: str, base: str | None, ours: str | None, theirs: str | None, label: str
) -> FileChange | None:
    if ours == theirs or theirs == base:
        return None
    if ours == base:
        status: FileStatus = "added" if base is None else "removed" if theirs is None else "updated"
        return FileChange(path, status, None, base, ours, theirs, theirs)
    if ours is None:
        return FileChange(path, "conflict", "you_deleted", base, ours, theirs, theirs)
    if theirs is None:
        return FileChange(path, "conflict", "template_deleted", base, ours, theirs, ours)
    merged = merge_text(base or "", ours, theirs, theirs_label=label)
    if merged.conflicts == 0:
        return FileChange(path, "merged", None, base, ours, theirs, merged.text)
    kind: ConflictKind = "both_added" if base is None else "both_changed"
    return FileChange(path, "conflict", kind, base, ours, theirs, merged.text)


def _dependency_change(
    name: str, base: str | None, ours: str | None, theirs: str | None
) -> DependencyChange | None:
    if ours == theirs or theirs == base:
        return None
    if ours == base:
        status: DependencyStatus = (
            "added" if base is None else "removed" if theirs is None else "updated"
        )
        return DependencyChange(name, status, base, ours, theirs, theirs)
    return DependencyChange(name, "conflict", base, ours, theirs, ours)


def resolve_app(
    merge: AppMerge,
    ours: dict[str, Any],
    *,
    files: dict[str, FileResolution],
    dependencies: dict[str, Choice],
) -> dict[str, Any]:
    """The merged app with every conflict answered, or ``AppTemplateError`` naming each gap."""
    problems: list[str] = []
    conflicted = {change.path for change in merge.file_conflicts()}
    for path in sorted(set(files) - conflicted):
        problems.append(f"{path} has no conflict to resolve.")
    for path in sorted(conflicted - set(files)):
        problems.append(f"Resolve the conflict in {path}.")
    for path, answer in files.items():
        if answer.content is not None and _has_markers(answer.content):
            problems.append(f"{path} still has conflict markers.")
    conflicted_packages = {change.name for change in merge.dependency_conflicts()}
    for name in sorted(set(dependencies) - conflicted_packages):
        problems.append(f"Package {name} has no conflict to resolve.")
    for name in sorted(conflicted_packages - set(dependencies)):
        problems.append(f"Choose your version or the template's for package {name}.")
    if problems:
        raise AppTemplateError(" ".join(problems))

    source_files = dict(ours["source_files"])
    for change in merge.files:
        written = files[change.path].content if change.status == "conflict" else change.result
        if written is None:
            source_files.pop(change.path, None)
        else:
            source_files[change.path] = written
    packages = dict(ours["dependencies"])
    for dependency in merge.dependencies:
        version = dependency.result
        if dependency.status == "conflict":
            version = (
                dependency.ours if dependencies[dependency.name] == "yours" else dependency.theirs
            )
        if version is None:
            packages.pop(dependency.name, None)
        else:
            packages[dependency.name] = version
    return {
        "source_files": source_files,
        "source_directories": list(merge.source_directories),
        "dependencies": packages,
    }


def _has_markers(text: str) -> bool:
    lines = text.splitlines()
    return any(line.startswith(OURS_MARKER) for line in lines) and any(
        line == SEPARATOR for line in lines
    )
