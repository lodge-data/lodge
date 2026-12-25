"""Shared types for app workspace source diagnostics."""

from __future__ import annotations

from dataclasses import dataclass

#: Source files the diagnostics parse as TypeScript or JavaScript.
SCRIPT_EXTENSIONS = (".tsx", ".ts", ".jsx", ".js")


@dataclass(frozen=True)
class Finding:
    """One advisory observation about the source tree."""

    kind: str
    path: str
    message: str

    def as_dict(self) -> dict[str, str]:
        return {"kind": self.kind, "path": self.path, "message": self.message}


__all__ = ["SCRIPT_EXTENSIONS", "Finding"]
