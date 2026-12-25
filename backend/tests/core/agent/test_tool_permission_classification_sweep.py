"""Every agent tool classifies itself completely, or not at all.

``ToolRegistry`` already refuses a mutating tool that overrides only one
of ``mutation_kind``/``preview`` -- but it can only refuse a tool that
something actually registers, and registration needs a project, a
session, and a conversation. A tool reachable from one code path and not
another therefore escapes the rail until a real run hits it, which is
exactly how ``apply_resolution_name_rules`` shipped half-classified and
killed every research turn on a project with entities.

This sweep needs none of that. Overriding is a property of the class, so
importing the modules is enough to assert the invariant across the whole
registry: a tool declares both halves of the permission contract, or
neither. "Neither" means read-only, and ``is_read_only`` is checked at
registration where an instance exists.
"""

from __future__ import annotations

import importlib
import pkgutil
from types import ModuleType

import pytest

import backend.core.agent as agent_package
from backend.core.agent.contracts import Tool

# Importing a module is enough to register its classes as subclasses, so
# the sweep is over whatever the package can reach.
_SKIP_MODULE_SUFFIXES = ("__main__",)


def _agent_modules() -> list[ModuleType]:
    modules: list[ModuleType] = []
    for info in pkgutil.walk_packages(agent_package.__path__, prefix=f"{agent_package.__name__}."):
        if info.name.endswith(_SKIP_MODULE_SUFFIXES):
            continue
        try:
            modules.append(importlib.import_module(info.name))
        except Exception as exc:  # pragma: no cover - surfaced as a failure below
            pytest.fail(f"agent module {info.name} failed to import: {exc!r}")
    return modules


def _tool_subclasses() -> list[type[Tool]]:
    _agent_modules()
    seen: dict[str, type[Tool]] = {}

    def walk(cls: type[Tool]) -> None:
        for sub in cls.__subclasses__():
            seen.setdefault(f"{sub.__module__}.{sub.__qualname__}", sub)
            walk(sub)

    walk(Tool)
    return list(seen.values())


def test_the_sweep_actually_finds_tools() -> None:
    """A sweep that silently matches nothing would pass forever."""

    # Suspect the instrument before trusting the green: this asserts the
    # collection worked, so the tests below cannot be vacuously true.
    assert len(_tool_subclasses()) > 20


def test_no_tool_is_half_classified() -> None:
    """Declaring one half of the contract and not the other is the bug."""

    offenders: list[str] = []
    for cls in _tool_subclasses():
        if not cls.__module__.startswith("backend."):
            continue
        classifies = cls.mutation_kind is not Tool.mutation_kind
        previews = cls.preview is not Tool.preview
        if classifies != previews:
            missing = "preview()" if classifies else "mutation_kind()"
            offenders.append(f"{cls.__module__}.{cls.__qualname__} is missing {missing}")

    assert not offenders, (
        "A mutating tool must override BOTH mutation_kind() and preview(), or the "
        "registry refuses it at startup and the whole agent run dies:\n  "
        + "\n  ".join(sorted(offenders))
    )
