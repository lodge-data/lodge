"""Edits that move the access functions from project keys to the tenant vocabulary.

Each entry names a function by its ``regprocedure`` text and lists exact edits to
its current definition. The migration applies them to the live definition, so a
function that drifted from what these edits expect fails the migration loudly
instead of being silently replaced. The definitions the edits replace are saved
first and restored by the downgrade.
"""

from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Edit:
    """Replace ``old`` with ``new``; ``old`` must occur exactly ``count`` times."""

    old: str
    new: str
    count: int = 1


@dataclass(frozen=True)
class Rx:
    """Regex substitution that must match exactly ``count`` times."""

    pattern: str
    repl: str
    count: int = 1


def apply(signature: str, definition: str, edits: tuple[Edit | Rx, ...]) -> str:
    for edit in edits:
        if isinstance(edit, Edit):
            found = definition.count(edit.old)
            if found != edit.count:
                raise RuntimeError(
                    f"{signature} has {found} of {edit.old!r}, expected {edit.count}"
                )
            definition = definition.replace(edit.old, edit.new)
        else:
            definition, found = re.subn(edit.pattern, edit.repl, definition)
            if found != edit.count:
                raise RuntimeError(
                    f"{signature} matches {edit.pattern!r} {found} times, expected {edit.count}"
                )
    return definition


# A visibility row is per principal and tuple in the tenant; the tuple's
# administering project is no longer a filter.
def no_visibility_project(count: int) -> tuple[Rx, ...]:
    return (Rx(r"\bv\.project_id\s*=\s*[\w.]+", "true", count),)


def tuple_scope(alias: str, project: str, count: int = 1) -> Rx:
    """A tuple belongs to the project's vocabulary scope, not only to the project."""
    return Rx(
        rf"\b{alias}\.project_id\s*=\s*{re.escape(project)}\b",
        f"public.lodge_access_in_scope({alias}.tenant_id, {alias}.project_id, {project})",
        count,
    )


def tuple_governed(alias: str, project: str, count: int = 1) -> Rx:
    """A tuple counts for the project: its own, or any in scope once it shares tuples."""
    return Rx(
        rf"\b{alias}\.project_id\s*=\s*{re.escape(project)}\b",
        f"public.lodge_access_project_governs({alias}.tenant_id, {alias}.project_id, {project})",
        count,
    )


def key_reach(alias: str, project: str, count: int = 1) -> Rx:
    return Rx(
        rf"\b{alias}\.project_id\s*=\s*{re.escape(project)}\b",
        f"public.lodge_access_key_in_project({alias}.id, {project})",
        count,
    )


def dimension_reach(alias: str, project: str, count: int = 1) -> Rx:
    return Rx(
        rf"\b{alias}\.project_id\s*=\s*{re.escape(project)}\b",
        f"public.lodge_access_dimension_in_project({alias}.id, {project})",
        count,
    )


def local_key(alias: str, count: int) -> Rx:
    """A dimension key compared with a name: compare the project's local name."""
    return Rx(
        rf"\b{alias}\.key\s*<>\s*'lodge_system'",
        f"public.lodge_access_local_key({alias}.key)<>'lodge_system'",
        count,
    )
