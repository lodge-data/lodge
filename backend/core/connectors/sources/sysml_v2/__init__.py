"""SysML v2 model connector (API server or uploaded standard-JSON export)."""

from __future__ import annotations

from backend.core.connectors.sources.sysml_v2.config import SysmlConfigError
from backend.core.connectors.sources.sysml_v2.normalize import normalize_items
from backend.core.connectors.sources.sysml_v2.source import SysmlV2Source

__all__ = ["SysmlConfigError", "SysmlV2Source", "normalize_items"]
