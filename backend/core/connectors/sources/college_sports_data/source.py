"""Shared source implementation for college sports data connectors."""

from __future__ import annotations

import json
import logging
from typing import Any, ClassVar, Mapping, Optional

import httpx

from backend.core.connectors.sources.base import Source, SourceOutputKind, Stream
from backend.core.connectors.sources.college_sports_data.config import (
    _normalize_api_key,
    _normalize_bool_default,
    _normalize_max_records,
    _normalize_max_requests,
    _normalize_stream_keys,
)
from backend.core.connectors.sources.college_sports_data.contracts import (
    _ITERATION_CONFIG_KEYS,
    _USER_AGENT,
    CollegeSportsDataConfigError,
    CollegeSportsStreamSpec,
)
from backend.core.connectors.sources.college_sports_data.errors import (
    categorize_college_sports_error,
)
from backend.core.connectors.sources.college_sports_data.progress import (
    ProgressReportingMixin,
    provider_rate_limit_progress_event,
)
from backend.core.connectors.sources.college_sports_data.records import _records_from_payload
from backend.core.connectors.sources.college_sports_data.schema import (
    _request_slicing_metadata,
)
from backend.core.connectors.sources.college_sports_data.stream import CollegeSportsDataStream
from backend.core.connectors.sources.errors import (
    ConnectorError,
    truncate_error_message,
)
from backend.core.connectors.sources.http_retry import (
    async_httpx_request_with_retries,
    httpx_request_with_retries,
)
from backend.core.connectors.sources.request_planner import (
    RequestPlanError,
    RequestPlanner,
    RequestPlanSpec,
)
from backend.core.connectors.sources.spec import SECRET_MARKER, ConfigSpec

logger = logging.getLogger(__name__)


class _CollegeSportsDataSource(ProgressReportingMixin, Source):
    OUTPUT_KINDS = ("tables",)
    _BASE_URL: ClassVar[str]
    _DISPLAY_NAME: ClassVar[str]
    _DOCUMENTATION_URL: ClassVar[str]
    _STREAMS: ClassVar[tuple[CollegeSportsStreamSpec, ...]]
    _DEFAULT_STREAMS: ClassVar[tuple[str, ...]]
    _CHECK_STREAM_KEY: ClassVar[str]
    _CONFIG_SCHEMA: ClassVar[dict[str, Any]]
    _FEATURE_RATE_LIMIT_NOTES: ClassVar[str]

    # Each sport declares its own SCOPE_FIELDS: only basketball has `season`.
    SCOPE_FIELDS: ClassVar[list[str]]

    def __init__(self, credentials: dict[str, Any], config: dict[str, Any]) -> None:
        super().__init__(credentials, config)
        self._api_key = _normalize_api_key(credentials)
        self._stream_defs = {stream.key: stream for stream in self._STREAMS}
        self._stream_keys = _normalize_stream_keys(
            config,
            default_streams=self._DEFAULT_STREAMS,
            stream_defs=self._stream_defs,
        )
        self._materialize_tables = bool(config.get("materialize_tables", True))
        self._max_records = _normalize_max_records(config)
        self._max_requests = _normalize_max_requests(config)
        self._auto_partition = _normalize_bool_default(config, "auto_partition", default=True)
        self._config_values = self._normalize_config(config)
        self._accumulator: dict[str, list[dict[str, Any]]] = {}
        self._discovery_cache: dict[str, tuple[Any, ...]] = {}
        self._records_cache: dict[str, list[Any]] = {}
        self._progress_reporter = None

    @classmethod
    def predict_table_names(cls, config: dict[str, Any]) -> Optional[list[str]]:
        stream_defs = {stream.key: stream for stream in cls._STREAMS}
        try:
            keys = _normalize_stream_keys(
                config,
                default_streams=cls._DEFAULT_STREAMS,
                stream_defs=stream_defs,
            )
        except CollegeSportsDataConfigError:
            return None
        return [stream_defs[key].table_name for key in keys]

    @classmethod
    def preview_output_kinds(cls, config: dict[str, Any]) -> tuple[SourceOutputKind, ...]:
        return ("tables",) if bool(config.get("materialize_tables", True)) else ("documents",)

    @classmethod
    def spec(cls) -> ConfigSpec:
        return ConfigSpec(
            connector_type=cls.connector_type,
            display_name=cls._DISPLAY_NAME,
            documentation_url=cls._DOCUMENTATION_URL,
            config_schema=cls._CONFIG_SCHEMA,
            credentials_schema={
                "type": "object",
                "title": "Authentication",
                "required": ["api_key"],
                "properties": {
                    "api_key": {
                        "type": "string",
                        "title": "API key",
                        "description": "Bearer API key from the data provider.",
                        SECRET_MARKER: True,
                    }
                },
            },
            supports_oauth=False,
            features={
                "supports_check_connection": True,
                "supports_incremental": False,
                "default_state_mode": "internal",
                "trigger_modes": ["scheduled", "manual"],
                "default_sync_interval_minutes": 1440,
                "minimum_sync_interval_minutes": 60,
                "tight_polling_creates_new_rows": False,
                "rate_limit_notes": cls._FEATURE_RATE_LIMIT_NOTES,
                "request_slicing": _request_slicing_metadata(
                    streams=cls._STREAMS,
                    default_streams=cls._DEFAULT_STREAMS,
                ),
            },
            handler_categories=[],
        )

    def _normalize_config(self, config: dict[str, Any]) -> dict[str, Any]:
        raise NotImplementedError

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self._api_key}",
            "User-Agent": _USER_AGENT,
            "Accept": "application/json",
        }

    def _params_for(self, spec: CollegeSportsStreamSpec) -> dict[str, Any]:
        params: dict[str, Any] = {}
        for param in spec.params:
            value = self._config_values.get(param.config_key)
            if value not in (None, ""):
                params[param.query_name] = value
        return params

    async def _request_params_for(
        self,
        spec: CollegeSportsStreamSpec,
        client: httpx.AsyncClient,
    ) -> list[dict[str, Any]]:
        planner = RequestPlanner(
            config_values=self._config_values,
            list_config_keys=_ITERATION_CONFIG_KEYS,
            max_requests=self._max_requests,
            discover_values=self._discover_partition_values if self._auto_partition else None,
        )
        try:
            return await planner.build(
                RequestPlanSpec(
                    name=spec.key,
                    params=spec.params,
                    required=spec.required_config,
                    required_any=spec.required_any_config,
                    auto_discover=spec.auto_discover_config,
                ),
                context=client,
            )
        except RequestPlanError as exc:
            raise CollegeSportsDataConfigError(str(exc)) from exc

    async def _discover_partition_values(
        self,
        field: str,
        spec: RequestPlanSpec,
        field_values: Mapping[str, tuple[Any, ...]],
        client: Any,
    ) -> tuple[Any, ...]:
        if field == "year":
            return await self._discover_year_values(client, spec, field_values)
        if field == "season":
            return await self._discover_season_values(client, spec, field_values)
        if field == "team":
            return await self._discover_team_values(client, field_values)
        if field == "conference":
            return await self._discover_conference_values(client)
        if field == "week":
            return await self._discover_week_values(client, field_values)
        return ()

    async def _discover_year_values(
        self,
        client: httpx.AsyncClient,
        spec: RequestPlanSpec,
        field_values: Mapping[str, tuple[Any, ...]],
    ) -> tuple[Any, ...]:
        if "year" not in spec.auto_discover:
            return ()
        if self.connector_type != "college_football_data":
            return ()
        if spec.name == "recruiting_players":
            cache_key = self._cache_key("year:cfbd_recruiting_players", field_values, include=())
            path = "/recruiting/teams"
        else:
            cache_key = self._cache_key("year:cfbd_elo_ratings", field_values, include=())
            path = "/ratings/elo"
        if cache_key in self._discovery_cache:
            return self._discovery_cache[cache_key]
        records = await self._fetch_discovery_records(client, path, params={})
        values = self._extract_int_values(records, ("year",))
        self._discovery_cache[cache_key] = values
        return values

    async def _discover_season_values(
        self,
        client: httpx.AsyncClient,
        spec: RequestPlanSpec,
        field_values: Mapping[str, tuple[Any, ...]],
    ) -> tuple[Any, ...]:
        if "season" not in spec.auto_discover:
            return ()
        if self.connector_type != "college_basketball_data":
            return ()
        cache_key = self._cache_key("season:cbbd_games", field_values, include=())
        if cache_key in self._discovery_cache:
            return self._discovery_cache[cache_key]
        records = await self._fetch_discovery_records(client, "/games", params={})
        values = self._extract_int_values(records, ("season",))
        self._discovery_cache[cache_key] = values
        return values

    async def _discover_team_values(
        self,
        client: httpx.AsyncClient,
        field_values: Mapping[str, tuple[Any, ...]],
    ) -> tuple[Any, ...]:
        cache_key = self._cache_key("team", field_values, include=("year", "season"))
        if cache_key in self._discovery_cache:
            return self._discovery_cache[cache_key]
        records: list[Any] = []
        discovery_params = self._team_discovery_params(field_values)
        for params in discovery_params:
            records.extend(await self._fetch_discovery_records(client, "/teams", params=params))
        values = self._extract_values(records, ("school", "team", "name", "displayName"))
        self._discovery_cache[cache_key] = values
        return values

    async def _discover_conference_values(self, client: httpx.AsyncClient) -> tuple[Any, ...]:
        cache_key = self._cache_key("conference", {}, include=())
        if cache_key in self._discovery_cache:
            return self._discovery_cache[cache_key]
        records = await self._fetch_discovery_records(client, "/conferences", params={})
        values = self._extract_values(
            records,
            ("abbreviation", "conference", "shortName", "short_name", "name"),
        )
        self._discovery_cache[cache_key] = values
        return values

    async def _discover_week_values(
        self,
        client: httpx.AsyncClient,
        field_values: Mapping[str, tuple[Any, ...]],
    ) -> tuple[Any, ...]:
        years = field_values.get("year") or ()
        if not years or self.connector_type != "college_football_data":
            return ()
        cache_key = self._cache_key("week", field_values, include=("year",))
        if cache_key in self._discovery_cache:
            return self._discovery_cache[cache_key]
        records: list[Any] = []
        for year in years:
            records.extend(await self._fetch_discovery_records(client, "/calendar", {"year": year}))
        values = self._extract_values(records, ("week",))
        self._discovery_cache[cache_key] = values
        return values

    def _team_discovery_params(
        self,
        field_values: Mapping[str, tuple[Any, ...]],
    ) -> list[dict[str, Any]]:
        if self.connector_type == "college_football_data":
            years = field_values.get("year") or ()
            return [{"year": year} for year in years] if years else [{}]
        seasons = field_values.get("season") or ()
        return [{"season": season} for season in seasons] if seasons else [{}]

    async def _fetch_discovery_records(
        self,
        client: httpx.AsyncClient,
        path: str,
        params: dict[str, Any],
    ) -> list[Any]:
        return await self._fetch_records(client, path, params)

    async def _fetch_records(
        self,
        client: httpx.AsyncClient,
        path: str,
        params: dict[str, Any],
    ) -> list[Any]:
        cache_key = self._records_cache_key(path, params)
        if cache_key in self._records_cache:
            return self._records_cache[cache_key]
        response = await async_httpx_request_with_retries(
            client,
            "GET",
            f"{self._BASE_URL}{path}",
            params=params or None,
            on_rate_limit=lambda response, attempt_number, max_attempts, delay_seconds: (
                self._emit_progress(
                    provider_rate_limit_progress_event(
                        display_name=self._DISPLAY_NAME,
                        path=path,
                        response=response,
                        attempt_number=attempt_number,
                        max_attempts=max_attempts,
                        delay_seconds=delay_seconds,
                        retrying=(attempt_number < max_attempts and delay_seconds is not None),
                    )
                )
            ),
        )
        response.raise_for_status()
        records = _records_from_payload(response.json())
        if path in {
            "/teams",
            "/conferences",
            "/calendar",
            "/ratings/elo",
            "/recruiting/teams",
            "/games",
        }:
            self._records_cache[cache_key] = records
        return records

    @staticmethod
    def _extract_values(records: list[Any], fields: tuple[str, ...]) -> tuple[Any, ...]:
        values: list[Any] = []
        seen: set[str] = set()
        for record in records:
            if not isinstance(record, dict):
                continue
            value = None
            for field in fields:
                candidate = record.get(field)
                if candidate not in (None, ""):
                    value = candidate
                    break
            if value in (None, ""):
                continue
            marker = str(value)
            if marker in seen:
                continue
            seen.add(marker)
            values.append(value)
        return tuple(values)

    @staticmethod
    def _extract_int_values(records: list[Any], fields: tuple[str, ...]) -> tuple[int, ...]:
        values: list[int] = []
        seen: set[int] = set()
        for raw in _CollegeSportsDataSource._extract_values(records, fields):
            if isinstance(raw, bool):
                continue
            try:
                value = int(raw)
            except (TypeError, ValueError):
                continue
            if value in seen:
                continue
            seen.add(value)
            values.append(value)
        return tuple(sorted(values))

    @staticmethod
    def _cache_key(
        field: str,
        field_values: Mapping[str, tuple[Any, ...]],
        *,
        include: tuple[str, ...],
    ) -> str:
        payload = {key: field_values.get(key, ()) for key in include}
        return f"{field}:{json.dumps(payload, sort_keys=True, default=str)}"

    @staticmethod
    def _records_cache_key(path: str, params: dict[str, Any]) -> str:
        return f"{path}:{json.dumps(params, sort_keys=True, default=str)}"

    def check_connection(self) -> tuple[bool, Optional[str]]:
        spec = self._stream_defs[self._CHECK_STREAM_KEY]
        try:
            with httpx.Client(timeout=15.0, headers=self._headers()) as client:
                response = httpx_request_with_retries(
                    client,
                    "GET",
                    f"{self._BASE_URL}{spec.path}",
                    params=self._params_for(spec),
                    max_attempts=2,
                    max_delay_seconds=5.0,
                )
                response.raise_for_status()
        except Exception as exc:  # noqa: BLE001 - Source contract: return, don't raise
            error = self.categorize_error(exc)
            return False, error.message or truncate_error_message(exc)
        return True, None

    def streams(self) -> list[Stream]:
        return [
            CollegeSportsDataStream(source=self, spec=self._stream_defs[key])
            for key in self._stream_keys
        ]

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

        import pandas as pd

        from backend.core.tables.ingestion.core import create_table_from_dataframe

        out: dict[str, Any] = {self.connector_type: {"tables": []}}
        for stream_name, records in self._accumulator.items():
            source_path = f"{self.connector_type}:{stream_name}"
            df = (
                pd.DataFrame(records)
                if records
                else pd.DataFrame(columns=["_lodge_record_id", "_lodge_stream"])
            )
            with session_factory() as session:
                dt = create_table_from_dataframe(
                    session=session,
                    project_id=connector.project_id,
                    display_name=stream_name,
                    df=df,
                    source_filename=source_path,
                    connector_config_id=connector.id,
                    source_path=source_path,
                )
                if dt.pk_columns is None:
                    dt.pk_columns = ["_lodge_record_id"]
                    session.add(dt)
                    session.commit()
                out[self.connector_type]["tables"].append(
                    {
                        "stream": stream_name,
                        "id": str(dt.id),
                        "rows": len(df),
                        "mode": "snapshot",
                    }
                )

        self._accumulator.clear()
        logger.info(
            "%s finalize_sync: connector=%s materialized %d tables",
            self.connector_type,
            connector.id,
            len(out[self.connector_type]["tables"]),
        )
        return out

    @staticmethod
    def categorize_error(exc: BaseException) -> ConnectorError:
        return categorize_college_sports_error(exc)
