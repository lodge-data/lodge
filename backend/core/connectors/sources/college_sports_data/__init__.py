"""CollegeFootballData.com and CollegeBasketballData.com connector sources.

Both services expose Swagger/OpenAPI 3 specs and use the same bearer
API-key authentication model. The concrete source classes below keep
the sport-specific endpoint catalogs separate while sharing the row
normalization, HTTP, and DataTable materialization path.
"""

from __future__ import annotations

import httpx

from backend.core.connectors.sources.college_sports_data.contracts import (
    CollegeSportsDataConfigError,
    CollegeSportsStreamSpec,
)
from backend.core.connectors.sources.college_sports_data.sources import (
    CollegeBasketballDataSource,
    CollegeFootballDataSource,
)
from backend.core.connectors.sources.college_sports_data.stream import CollegeSportsDataStream

__all__ = [
    "CollegeBasketballDataSource",
    "CollegeFootballDataSource",
    "CollegeSportsDataConfigError",
    "CollegeSportsDataStream",
    "CollegeSportsStreamSpec",
    "httpx",
]
