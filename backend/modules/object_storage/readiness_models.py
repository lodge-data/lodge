"""Provider-neutral object-storage readiness result models."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional

STATUS_OK = "ok"
STATUS_ADVISORY = "advisory"
STATUS_FAILED = "failed"
STATUS_NOT_APPLICABLE = "not_applicable"


@dataclass(frozen=True)
class ObjectStorageGate:
    name: str
    status: str
    value: Optional[str]
    message: str


@dataclass
class ObjectStorageReadiness:
    backend_type: str
    bucket: Optional[str]
    checked_at: datetime
    ready: bool = True
    gates: list[ObjectStorageGate] = field(default_factory=list)


__all__ = [
    "ObjectStorageGate",
    "ObjectStorageReadiness",
    "STATUS_ADVISORY",
    "STATUS_FAILED",
    "STATUS_NOT_APPLICABLE",
    "STATUS_OK",
]
