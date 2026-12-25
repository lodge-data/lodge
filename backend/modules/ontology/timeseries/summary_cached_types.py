"""Typed results returned by the cohort summary cache."""

import uuid
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class CachedCohortProjection:
    summaries: dict[uuid.UUID, list[dict[str, Any]]]
    revision: str | None
    fresh: bool


@dataclass(frozen=True)
class CachedCohortIndex:
    index: dict[str, Any]
    revision: str | None
    fresh: bool
