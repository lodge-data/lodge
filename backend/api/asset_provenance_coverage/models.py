"""Coverage-unit models for provenance scans."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Coverage:
    unit: str
    all_units: frozenset[str]

    @property
    def enabled(self) -> bool:
        return bool(self.all_units)


__all__ = ["Coverage"]
