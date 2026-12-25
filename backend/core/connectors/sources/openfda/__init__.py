"""openFDA connector source facade.

The implementation is split into focused sibling modules while this
module preserves the historical import path and registry side effects.
"""

from __future__ import annotations

import httpx

from backend.core.connectors.sources.openfda.config import OpenFDAConfigError
from backend.core.connectors.sources.openfda.source import OpenFDASource
from backend.core.connectors.sources.openfda.stream import OpenFDADrugStream

__all__ = [
    "OpenFDAConfigError",
    "OpenFDADrugStream",
    "OpenFDASource",
    "httpx",
]
