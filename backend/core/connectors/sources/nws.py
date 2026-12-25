"""National Weather Service (api.weather.gov) connector.

Two streams, each a row-per-entity DataTable the ontology maps directly:

``active_alerts``
    Every alert currently in effect (``/alerts/active``), one row per
    alert with its CAP properties flattened, its own polygon as GeoJSON
    text when it has one, and the ids of the forecast/county zones it
    applies to. Most alerts carry no polygon of their own; the zone ids are
    how they reach the map, through a relationship to the zones below.

``zones``
    The NWS zones for the configured states and zone types (forecast,
    county, fire), one row per zone with its polygon as GeoJSON text. The
    list endpoint answers without geometry, so each zone is fetched once;
    a state is a few dozen to a few hundred zones. States are required for
    this stream so a sync is never a crawl of the whole country by accident.

Rows land as DataTables (``materialize_tables``, on by default) rather
than as corpus documents: a zone polygon is not a thing to read, and an
alert's text is already on its row. No credentials; NWS asks every client
to identify itself, so the User-Agent carries a contact the operator sets.
"""

from __future__ import annotations

import json
import logging
from collections.abc import AsyncIterator
from typing import Any, ClassVar, Optional

import httpx

from backend.core.connectors.sources.base import (
    Source,
    SourceOutputKind,
    StateMode,
    Stream,
    StreamRecord,
    SyncMode,
)
from backend.core.connectors.sources.errors import (
    ConnectorError,
    ConnectorErrorKind,
    classify_common_errors,
    classify_http_status_error,
    truncate_error_message,
)
from backend.core.connectors.sources.http_retry import (
    async_httpx_request_with_retries,
    httpx_request_with_retries,
)
from backend.core.connectors.sources.registry import SourceRegistry
from backend.core.connectors.sources.spec import ConfigSpec
from backend.core.connectors.sources.tabular_sync import commit_tabular_table

logger = logging.getLogger(__name__)

NWS_BASE_URL = "https://api.weather.gov"
ALERTS_URL = f"{NWS_BASE_URL}/alerts/active"
ZONES_URL = f"{NWS_BASE_URL}/zones"
ZONE_TYPES: tuple[str, ...] = ("forecast", "county", "fire")
DEFAULT_CONTACT = "Lodge (https://lodgeplatform.com)"
ALERTS_STREAM = "active_alerts"
ZONES_STREAM = "zones"
_TIMEOUT_SECONDS = 30.0

#: The CAP properties an alert row carries, as ``(row column, NWS field)``.
ALERT_FIELDS: tuple[tuple[str, str], ...] = (
    ("event", "event"),
    ("severity", "severity"),
    ("certainty", "certainty"),
    ("urgency", "urgency"),
    ("status", "status"),
    ("message_type", "messageType"),
    ("category", "category"),
    ("headline", "headline"),
    ("description", "description"),
    ("instruction", "instruction"),
    ("area_desc", "areaDesc"),
    ("sender_name", "senderName"),
    ("sent", "sent"),
    ("effective", "effective"),
    ("onset", "onset"),
    ("expires", "expires"),
    ("ends", "ends"),
)


class NwsConfigError(ValueError):
    """A ``config`` value this connector cannot act on."""


def zone_id_from_url(url: Any) -> Optional[str]:
    """``https://api.weather.gov/zones/forecast/IAZ001`` -> ``IAZ001``."""

    if not isinstance(url, str):
        return None
    tail = url.rstrip("/").rsplit("/", 1)[-1].strip().upper()
    return tail if tail and tail.isalnum() else None


def alert_row(feature: dict[str, Any]) -> Optional[dict[str, Any]]:
    """One alert row from a GeoJSON feature, or None for a malformed one."""

    properties = feature.get("properties")
    if not isinstance(properties, dict):
        return None
    alert_id = str(properties.get("id") or feature.get("id") or "").strip()
    if not alert_id:
        return None
    row: dict[str, Any] = {"alert_id": alert_id}
    for column, field in ALERT_FIELDS:
        value = properties.get(field)
        row[column] = value if isinstance(value, (str, int, float)) or value is None else str(value)
    zone_urls = [url for url in (properties.get("affectedZones") or []) if isinstance(url, str)]
    zone_ids = [zone_id for zone_id in (zone_id_from_url(url) for url in zone_urls) if zone_id]
    row["affected_zone_ids"] = json.dumps(zone_ids)
    row["affected_zone_count"] = len(zone_ids)
    geometry = feature.get("geometry")
    row["geom_geojson"] = json.dumps(geometry) if isinstance(geometry, dict) else None
    return row


def zone_row(feature: dict[str, Any], *, zone_type: str) -> Optional[dict[str, Any]]:
    properties = feature.get("properties")
    if not isinstance(properties, dict):
        return None
    zone_id = str(properties.get("id") or "").strip().upper()
    if not zone_id:
        return None
    geometry = feature.get("geometry")
    office = properties.get("cwa") or properties.get("forecastOffice")
    return {
        "zone_id": zone_id,
        "name": properties.get("name"),
        "state": properties.get("state"),
        "zone_type": zone_type,
        "forecast_office": ",".join(office) if isinstance(office, list) else office,
        "zone_url": properties.get("@id"),
        "geom_geojson": json.dumps(geometry) if isinstance(geometry, dict) else None,
    }


def parse_states(value: Any) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise NwsConfigError("states must be an array of two-letter state codes")
    states: list[str] = []
    for item in value:
        if not isinstance(item, str):
            raise NwsConfigError("states must contain only strings")
        code = item.strip().upper()
        if not code:
            continue
        if len(code) != 2 or not code.isalpha():
            raise NwsConfigError(f"states entries must be two-letter codes, not {item!r}")
        if code not in states:
            states.append(code)
    return states


def parse_zone_types(value: Any) -> list[str]:
    if value is None:
        return ["forecast"]
    if not isinstance(value, list) or not value:
        raise NwsConfigError("zone_types must be a non-empty array")
    types: list[str] = []
    for item in value:
        if not isinstance(item, str) or item.strip().lower() not in ZONE_TYPES:
            raise NwsConfigError(f"zone_types entries must be one of {', '.join(ZONE_TYPES)}")
        kind = item.strip().lower()
        if kind not in types:
            types.append(kind)
    return types


class _NwsStream(Stream):
    state_mode: ClassVar[StateMode] = "internal"

    def __init__(self, *, source: NwsSource, name: str, primary_key: str) -> None:
        self._source = source
        self.name = name  # type: ignore[misc]
        self.primary_key = primary_key  # type: ignore[misc]
        self.emit_documents = not source._materialize_tables  # type: ignore[misc]

    def _emit(self, row: dict[str, Any]) -> StreamRecord:
        if self._source._materialize_tables:
            self._source._accumulator.setdefault(self.name, []).append(row)
        return StreamRecord(data=row, file_info=None)

    def get_updated_state(
        self,
        current_stream_state: Optional[dict[str, Any]],
        latest_record_data: dict[str, Any],
    ) -> dict[str, Any]:
        del latest_record_data
        return dict(current_stream_state or {})


class NwsAlertsStream(_NwsStream):
    """Active alerts as rows; the configured states narrow them."""

    def __init__(self, *, source: NwsSource) -> None:
        super().__init__(source=source, name=ALERTS_STREAM, primary_key="alert_id")

    async def read_records(
        self,
        sync_mode: SyncMode,
        stream_state: Optional[dict[str, Any]] = None,
    ) -> AsyncIterator[StreamRecord]:
        del sync_mode, stream_state
        source = self._source
        async with httpx.AsyncClient(timeout=_TIMEOUT_SECONDS, headers=source.headers()) as client:
            payload = await source.get_json(client, ALERTS_URL, {"status": "actual"})
        # Cancellation is the reader's: the internal-state reader checks the
        # operator's cancel between records it receives from this generator.
        for feature in payload.get("features") or []:
            if not isinstance(feature, dict):
                continue
            row = alert_row(feature)
            if row is None:
                continue
            if source._states:
                zone_ids = json.loads(row["affected_zone_ids"])
                if not any(zone_id[:2] in source._states for zone_id in zone_ids):
                    continue
            yield self._emit(row)


class NwsZonesStream(_NwsStream):
    """Zones with geometry for the configured states and zone types."""

    def __init__(self, *, source: NwsSource) -> None:
        super().__init__(source=source, name=ZONES_STREAM, primary_key="zone_id")

    async def read_records(
        self,
        sync_mode: SyncMode,
        stream_state: Optional[dict[str, Any]] = None,
    ) -> AsyncIterator[StreamRecord]:
        del sync_mode, stream_state
        source = self._source
        async with httpx.AsyncClient(timeout=_TIMEOUT_SECONDS, headers=source.headers()) as client:
            for zone_type in source._zone_types:
                for state in source._states:
                    listing = await source.get_json(
                        client, ZONES_URL, {"type": zone_type, "area": state}
                    )
                    for feature in listing.get("features") or []:
                        if not isinstance(feature, dict):
                            continue
                        zone_url = (feature.get("properties") or {}).get("@id")
                        # Only the zones the API itself names; a listing that
                        # pointed elsewhere would otherwise steer the fetch.
                        if not isinstance(zone_url, str) or not zone_url.startswith(
                            f"{ZONES_URL}/"
                        ):
                            continue
                        detail = await source.get_json(client, zone_url, None)
                        row = zone_row(detail, zone_type=zone_type)
                        if row is not None:
                            yield self._emit(row)


@SourceRegistry.register
class NwsSource(Source):
    connector_type: ClassVar[str] = "nws"
    OUTPUT_KINDS = ("tables",)
    SCOPE_FIELDS: ClassVar[list[str]] = ["states", "zone_types"]
    DEFAULT_ENTITY_MODEL = "row_per_entity"

    @classmethod
    def predict_table_names(cls, config: dict[str, Any]) -> Optional[list[str]]:
        try:
            states = parse_states(config.get("states"))
        except NwsConfigError:
            return None
        return [ALERTS_STREAM, ZONES_STREAM] if states else [ALERTS_STREAM]

    @classmethod
    def preview_output_kinds(cls, config: dict[str, Any]) -> tuple[SourceOutputKind, ...]:
        return ("tables",) if bool(config.get("materialize_tables", True)) else ("documents",)

    def __init__(self, credentials: dict[str, Any], config: dict[str, Any]) -> None:
        super().__init__(credentials, config)
        self._states = parse_states(config.get("states"))
        self._zone_types = parse_zone_types(config.get("zone_types"))
        self._contact = str(config.get("contact") or "").strip() or DEFAULT_CONTACT
        self._materialize_tables: bool = bool(config.get("materialize_tables", True))
        self._accumulator: dict[str, list[dict[str, Any]]] = {}

    def headers(self) -> dict[str, str]:
        return {"User-Agent": self._contact, "Accept": "application/geo+json"}

    async def get_json(
        self, client: httpx.AsyncClient, url: str, params: Optional[dict[str, str]]
    ) -> dict[str, Any]:
        response = await async_httpx_request_with_retries(client, "GET", url, params=params)
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, dict):
            raise ValueError(f"{url} did not answer with a JSON object")
        return payload

    def check_connection(self) -> tuple[bool, Optional[str]]:
        params = {"status": "actual"}
        if self._states:
            params["area"] = self._states[0]
        try:
            with httpx.Client(timeout=10.0, headers=self.headers()) as client:
                response = httpx_request_with_retries(client, "GET", ALERTS_URL, params=params)
                response.raise_for_status()
        except Exception as exc:
            error = classify_common_errors(exc)
            if error is not None:
                return False, error.message
            return False, truncate_error_message(exc)
        return True, None

    def streams(self) -> list[Stream]:
        return [NwsAlertsStream(source=self), NwsZonesStream(source=self)]

    def materialized_source_path(self, stream: Stream) -> Optional[str]:
        if not self._materialize_tables:
            return None
        return f"{self.connector_type}:{stream.name}"

    def finalize_sync(
        self,
        *,
        session_factory: Any,
        connector: Any,
        processed_document_ids: list[Any],
    ) -> dict[str, Any]:
        del processed_document_ids
        if not self._materialize_tables or not self._accumulator:
            return {}
        out: dict[str, Any] = {self.connector_type: {"tables": []}}
        for stream in self.streams():
            rows = self._accumulator.get(stream.name) or []
            summary = commit_tabular_table(
                session_factory=session_factory,
                connector=connector,
                rows=rows,
                display_name=stream.name,
                source_path=f"{self.connector_type}:{stream.name}",
                key_columns=[str(stream.primary_key)],
            )
            if summary:
                out[self.connector_type]["tables"].append(summary)
        self._accumulator.clear()
        logger.info(
            "NWS finalize_sync: connector=%s materialized %d tables",
            connector.id,
            len(out[self.connector_type]["tables"]),
        )
        return out

    @classmethod
    def spec(cls) -> ConfigSpec:
        return ConfigSpec(
            connector_type=cls.connector_type,
            display_name="National Weather Service",
            documentation_url="https://www.weather.gov/documentation/services-web-api",
            config_schema={
                "type": "object",
                "properties": {
                    "states": {
                        "type": "array",
                        "title": "States",
                        "description": (
                            "Two-letter state codes, e.g. IA, MO. Required for the "
                            "zones table, which fetches every zone of each state; "
                            "also narrows active alerts to those touching these "
                            "states. Leave empty for every active alert nationwide "
                            "and no zones."
                        ),
                        "items": {"type": "string"},
                    },
                    "zone_types": {
                        "type": "array",
                        "title": "Zone types",
                        "description": "Which NWS zones to load: forecast (default), county, fire.",
                        "items": {"type": "string", "enum": list(ZONE_TYPES)},
                        "default": ["forecast"],
                    },
                    "contact": {
                        "type": "string",
                        "title": "Contact for the NWS User-Agent",
                        "description": (
                            "NWS asks every client to identify itself with a contact "
                            "(an email or URL) so it can reach you about problems."
                        ),
                        "default": DEFAULT_CONTACT,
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
                "default_sync_interval_minutes": 10,
            },
        )

    @staticmethod
    def categorize_error(exc: BaseException) -> ConnectorError:
        common = classify_common_errors(exc)
        if common is not None:
            return common
        if isinstance(exc, NwsConfigError):
            return ConnectorError.from_kind(
                ConnectorErrorKind.CONFIG_INVALID, message=truncate_error_message(exc)
            )
        if isinstance(exc, httpx.HTTPStatusError):
            return classify_http_status_error(
                exc,
                status_400=ConnectorErrorKind.CONFIG_INVALID,
                status_404=ConnectorErrorKind.CONFIG_INVALID,
            )
        if isinstance(exc, httpx.HTTPError):
            return ConnectorError.from_kind(
                ConnectorErrorKind.NETWORK, message=truncate_error_message(exc)
            )
        return ConnectorError.from_kind(
            ConnectorErrorKind.UNKNOWN, message=truncate_error_message(exc)
        )


__all__ = ["NwsSource", "alert_row", "zone_row", "zone_id_from_url"]
