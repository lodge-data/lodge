"""Config spec for the USGS earthquakes source."""

from __future__ import annotations

from backend.core.connectors.sources.spec import ConfigSpec
from backend.core.connectors.sources.usgs_earthquakes.config import _SUPPORTED_FEEDS


def build_usgs_earthquakes_spec(connector_type: str) -> ConfigSpec:
    return ConfigSpec(
        connector_type=connector_type,
        display_name="USGS Earthquakes",
        documentation_url="https://earthquake.usgs.gov/earthquakes/feed/v1.0/csv.php",
        config_schema={
            "type": "object",
            "properties": {
                "feed": {
                    "type": "string",
                    "enum": list(_SUPPORTED_FEEDS),
                    "default": "all_day",
                    "title": "Feed window",
                    "description": (
                        "USGS publishes rolling-window summary feeds. "
                        "``all_hour`` (~5-50 events) is best for live demo "
                        "polling; ``all_day`` (~250) is the comfortable "
                        "default; ``all_week`` (~2k) and ``all_month`` "
                        "(~10k) for richer datasets."
                    ),
                },
                "include_derived_geometry": {
                    "type": "boolean",
                    "default": True,
                    "title": "Derive WKT + GeoJSON columns",
                    "description": (
                        "Adds ``geom_wkt`` and ``geom_geojson`` columns "
                        "so one DataTable exercises every geographic "
                        "mapping. Disable to land just the raw lat/lon "
                        "if you don't need the wkt/geojson paths."
                    ),
                },
                "materialize_tables": {
                    "type": "boolean",
                    "default": True,
                    "title": "Materialize as DataTables",
                },
            },
        },
        credentials_schema={"type": "object", "properties": {}},
        features={
            "supports_check_connection": True,
            "supports_incremental": False,
            "default_state_mode": "internal",
            "trigger_modes": ["scheduled", "manual"],
            "default_sync_interval_minutes": 15,
            "minimum_sync_interval_minutes": 5,
            "tight_polling_creates_new_rows": False,
            "rate_limit_notes": (
                "USGS publishes the summary feeds with a CDN cache; "
                "polling more than once per minute is wasteful. The "
                "all_hour feed itself updates every minute."
            ),
        },
        handler_categories=[],
    )
