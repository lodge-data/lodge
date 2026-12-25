"""Validated source contract for code-backed React workspaces."""

from __future__ import annotations

import re
from pathlib import PurePosixPath

MAX_SOURCE_FILES = 500
MAX_SOURCE_DIRECTORIES = 2_000
MAX_SOURCE_FILE_BYTES = 1024 * 1024
MAX_SOURCE_BYTES = 10 * 1024 * 1024
MAX_DEPENDENCIES = 100
MAX_DEPENDENCY_NAME_LENGTH = 214
MAX_DEPENDENCY_VERSION_LENGTH = 128
MAX_NAME_LENGTH = 512
MAX_DESCRIPTION_LENGTH = 4096
REQUIRED_ENTRY_PATH = "src/main.tsx"
# The two formats ``patch`` accepts, shown to every caller that writes one: the
# public schema, the agent tools and each patch or validation error.
UNIFIED_DIFF_EXAMPLE = """\
--- a/src/App.tsx
+++ b/src/App.tsx
@@ -1,2 +1,2 @@
 import { useState } from 'react';
-const title = 'Old';
+const title = 'New';"""
APPLY_PATCH_EXAMPLE = """\
*** Begin Patch
*** Update File: src/App.tsx
@@
-const title = 'Old';
+const title = 'New';
*** End Patch"""
SOURCE_EDIT_HINT = (
    "Accepted patch formats. A standard unified diff (git diff), the default:\n"
    f"{UNIFIED_DIFF_EXAMPLE}\n"
    "Or the apply_patch envelope:\n"
    f"{APPLY_PATCH_EXAMPLE}\n"
    "Copy context lines from the current file. Send only what changes: patch for edits, "
    "files_upsert with the whole contents of each new or rewritten file, and delete_paths. "
    "Never resend unchanged files."
)
_PACKAGE_NAME_RE = re.compile(
    r"^(?:@[a-z0-9][a-z0-9._~-]*/)?[a-z0-9][a-z0-9._~-]*$",
    re.IGNORECASE,
)
_EXACT_SEMVER_RE = re.compile(
    r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)"
    r"(?:-(?:(?:0|[1-9]\d*)|(?:\d*[A-Za-z-][0-9A-Za-z-]*))"
    r"(?:\.(?:(?:0|[1-9]\d*)|(?:\d*[A-Za-z-][0-9A-Za-z-]*)))*)?"
    r"(?:\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?$"
)


def validate_name(value: str) -> str:
    if not isinstance(value, str):
        raise ValueError("name must be text")
    normalized = value.strip()
    if not normalized or len(normalized) > MAX_NAME_LENGTH:
        raise ValueError(f"name must contain 1-{MAX_NAME_LENGTH} characters")
    return normalized


def validate_description(value: str | None) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or len(value) > MAX_DESCRIPTION_LENGTH:
        raise ValueError(f"description must contain at most {MAX_DESCRIPTION_LENGTH} characters")
    return value.strip() or None


def validate_source_files(value: dict[str, str]) -> dict[str, str]:
    """A complete source tree: valid entries that include the app entry point."""

    normalized = validate_source_entries(value)
    if REQUIRED_ENTRY_PATH not in normalized:
        raise ValueError(f"source_files must include {REQUIRED_ENTRY_PATH}")
    return normalized


def validate_source_entries(value: dict[str, str]) -> dict[str, str]:
    """Paths and contents within limits; a subset of a tree passes too."""

    if not isinstance(value, dict):
        raise ValueError("source_files must be an object mapping paths to complete text")
    if len(value) > MAX_SOURCE_FILES:
        raise ValueError(f"source_files exceeds the {MAX_SOURCE_FILES}-file limit")
    normalized: dict[str, str] = {}
    total_bytes = 0
    for raw_path, content in value.items():
        path = validate_source_path(raw_path)
        if not isinstance(content, str):
            raise ValueError(f"source file {path!r} must contain text")
        size = len(content.encode("utf-8"))
        if size > MAX_SOURCE_FILE_BYTES:
            raise ValueError(f"source file {path!r} exceeds the {MAX_SOURCE_FILE_BYTES}-byte limit")
        total_bytes += size
        if total_bytes > MAX_SOURCE_BYTES:
            raise ValueError(f"source_files exceeds the {MAX_SOURCE_BYTES}-byte total limit")
        normalized[path] = content
    sorted_paths = sorted(normalized)
    for index, path in enumerate(sorted_paths[:-1]):
        if sorted_paths[index + 1].startswith(f"{path}/"):
            raise ValueError(f"source path {path!r} cannot be both a file and a directory")
    return normalized


def validate_source_directories(
    value: list[str],
    source_files: dict[str, str] | None = None,
) -> list[str]:
    if not isinstance(value, list):
        raise ValueError("source_directories must be an array of relative paths")
    if len(value) > MAX_SOURCE_DIRECTORIES:
        raise ValueError(f"source_directories exceeds the {MAX_SOURCE_DIRECTORIES}-directory limit")
    normalized = sorted({validate_source_path(path) for path in value})
    if source_files is not None:
        file_paths = set(source_files)
        for directory in normalized:
            if directory in file_paths or any(
                directory.startswith(f"{file_path}/") for file_path in file_paths
            ):
                raise ValueError(f"source path {directory!r} cannot be both a file and a directory")
    return normalized


def validate_dependencies(value: dict[str, str]) -> dict[str, str]:
    if not isinstance(value, dict):
        raise ValueError("dependencies must be an object mapping package names to versions")
    if len(value) > MAX_DEPENDENCIES:
        raise ValueError(f"dependencies exceeds the {MAX_DEPENDENCIES}-package limit")
    normalized: dict[str, str] = {}
    for name, version in value.items():
        if not isinstance(name, str) or not name or len(name) > MAX_DEPENDENCY_NAME_LENGTH:
            raise ValueError("dependency names must be non-empty bounded strings")
        if not _PACKAGE_NAME_RE.fullmatch(name) or ".." in name:
            raise ValueError(f"invalid dependency name {name!r}")
        if not isinstance(version, str) or len(version) > MAX_DEPENDENCY_VERSION_LENGTH:
            raise ValueError(f"dependency {name!r} must use an exact semantic version")
        normalized_version = version.strip()
        if not _EXACT_SEMVER_RE.fullmatch(normalized_version):
            raise ValueError(f"dependency {name!r} must use an exact semantic version")
        normalized[name] = normalized_version
    return normalized


def validate_source_path(value: object) -> str:
    if not isinstance(value, str) or not value or len(value) > 512:
        raise ValueError("source paths must be non-empty strings of at most 512 characters")
    if "\\" in value or "\x00" in value or value.startswith("/"):
        raise ValueError(f"invalid source path {value!r}")
    path = PurePosixPath(value)
    if str(path) != value or any(part in {"", ".", ".."} for part in path.parts):
        raise ValueError(f"source path must be normalized and relative: {value!r}")
    return value


__all__ = [
    "APPLY_PATCH_EXAMPLE",
    "UNIFIED_DIFF_EXAMPLE",
    "MAX_DEPENDENCIES",
    "MAX_DESCRIPTION_LENGTH",
    "MAX_NAME_LENGTH",
    "MAX_SOURCE_BYTES",
    "MAX_SOURCE_DIRECTORIES",
    "MAX_SOURCE_FILES",
    "REQUIRED_ENTRY_PATH",
    "SOURCE_EDIT_HINT",
    "validate_dependencies",
    "validate_description",
    "validate_name",
    "validate_source_entries",
    "validate_source_files",
    "validate_source_directories",
    "validate_source_path",
]
