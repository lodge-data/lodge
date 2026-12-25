"""Probe registry — name → check function.

A probe is a callable that returns a :class:`ProbeResult`. The
registry is a process-wide dict; the starter probes register
themselves at module import time so the runner picks them up.
Operators add new probes by importing
:func:`register_probe` and calling it with a fresh probe
function.

The registry is intentionally write-once-per-name: registering
the same name twice raises so a typo when renaming a probe
doesn't silently let two probes share a slot.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Optional


@dataclass(frozen=True)
class ProbeResult:
    """One probe-tick outcome. ``ok=True`` means the check passed;
    ``error_text`` is operator-readable detail when ``ok=False``."""

    ok: bool
    error_text: Optional[str] = None


ProbeFunc = Callable[[], ProbeResult]


_REGISTRY: dict[str, ProbeFunc] = {}


def register_probe(name: str, fn: ProbeFunc) -> None:
    """Register a probe under ``name``. Re-registering raises so
    typos in renames surface loudly instead of silently colliding."""
    if not name:
        raise ValueError("probe name must be non-empty")
    if name in _REGISTRY:
        raise ValueError(f"probe {name!r} already registered")
    _REGISTRY[name] = fn


def get_probe(name: str) -> ProbeFunc:
    return _REGISTRY[name]


def all_probes() -> list[tuple[str, ProbeFunc]]:
    """Snapshot of (name, fn) pairs in insertion order. The
    runner iterates this list each tick — no late-binding
    surprises if a probe is registered while a tick is mid-loop."""
    return list(_REGISTRY.items())


def _reset_for_tests() -> None:
    """Test-only helper — wipes the registry so per-test
    fixtures can install their own probes without leaking
    across cases. Not part of the public API."""
    _REGISTRY.clear()


__all__ = [
    "ProbeFunc",
    "ProbeResult",
    "all_probes",
    "get_probe",
    "register_probe",
]
