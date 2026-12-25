"""Source implementation for FRED economic data."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any, Callable, ClassVar, Optional

import httpx

from backend.core.connectors.sources.base import Source, SourceOutputKind, Stream
from backend.core.connectors.sources.config_coerce import coerce_int
from backend.core.connectors.sources.errors import (
    ConnectorError,
    ConnectorErrorKind,
    classify_common_errors,
    classify_http_status_error,
    truncate_error_message,
)
from backend.core.connectors.sources.fred.config import (
    _DEFAULT_OUTPUT_TABLE_NAME,
    _DEFAULT_TIMEOUT_SECONDS,
    _DEFAULT_USER_AGENT,
    _FRED_BASE,
    _MAX_TIMEOUT_SECONDS,
    _MIN_TIMEOUT_SECONDS,
    FREDConfigError,
    _coerce_observation_start,
    _coerce_series_ids,
)
from backend.core.connectors.sources.fred.spec import build_fred_spec
from backend.core.connectors.sources.fred.stream import FREDSeriesStream
from backend.core.connectors.sources.http_retry import async_httpx_request_with_retries
from backend.core.connectors.sources.registry import SourceRegistry
from backend.core.connectors.sources.spec import ConfigSpec
from backend.core.connectors.sources.tabular_sync import commit_tabular_table

if TYPE_CHECKING:
    from sqlmodel import Session

logger = logging.getLogger(__name__)

_SERIES_KIND = "FRED series"
_SERIES_REASON = (
    "FRED says this series does not exist, so it may have been discontinued or misspelled. "
    "Check the series id, or remove it from this connection's series ids."
)


@SourceRegistry.register
class FREDSource(Source):
    """FRED economic-data connector."""

    connector_type: ClassVar[str] = "fred"
    OUTPUT_KINDS = ("tables",)
    SCOPE_FIELDS: ClassVar[list[str]] = ["series_ids"]
    DEFAULT_ENTITY_MODEL = "time_series"

    @classmethod
    def predict_table_names(cls, config: dict[str, Any]) -> Optional[list[str]]:
        name = config.get("output_table_name")
        if isinstance(name, str) and name.strip():
            return [name.strip()]
        return [_DEFAULT_OUTPUT_TABLE_NAME]

    @classmethod
    def preview_output_kinds(cls, config: dict[str, Any]) -> tuple[SourceOutputKind, ...]:
        del config
        return ("tables",)

    def __init__(self, credentials: dict[str, Any], config: dict[str, Any]) -> None:
        super().__init__(credentials, config)

        api_key = credentials.get("api_key") if isinstance(credentials, dict) else None
        if not isinstance(api_key, str) or not api_key.strip():
            raise FREDConfigError(
                "FRED source requires credentials.api_key (free key from "
                "https://fred.stlouisfed.org/docs/api/api_key.html)."
            )
        self._api_key: str = api_key.strip()

        self._series_ids: list[str] = _coerce_series_ids(config.get("series_ids"))
        self._observation_start: Optional[str] = _coerce_observation_start(
            config.get("observation_start")
        )

        raw_name = config.get("output_table_name")
        self._output_table_name: str = (
            raw_name.strip()
            if isinstance(raw_name, str) and raw_name.strip()
            else _DEFAULT_OUTPUT_TABLE_NAME
        )

        raw_ua = config.get("user_agent")
        self._user_agent: str = (
            raw_ua.strip() if isinstance(raw_ua, str) and raw_ua.strip() else _DEFAULT_USER_AGENT
        )

        self._timeout_seconds: int = coerce_int(
            config.get("request_timeout_seconds"),
            field="request_timeout_seconds",
            default=_DEFAULT_TIMEOUT_SECONDS,
            minimum=_MIN_TIMEOUT_SECONDS,
            maximum=_MAX_TIMEOUT_SECONDS,
            error_class=FREDConfigError,
        )

        self._accumulator: list[dict[str, Any]] = []
        self._pending_state: dict[str, dict[str, Any]] = {}

    def __repr__(self) -> str:
        return (
            f"<FREDSource series_count={len(self._series_ids)} "
            f"output_table={self._output_table_name!r}>"
        )

    def check_connection(self) -> tuple[bool, Optional[str]]:
        """Probe FRED by requesting metadata for the first configured series."""

        if not self._series_ids:
            return True, None
        first = self._series_ids[0]
        url = f"{_FRED_BASE}/series"
        params = {
            "series_id": first,
            "api_key": self._api_key,
            "file_type": "json",
        }
        try:
            with httpx.Client(timeout=10.0, headers={"User-Agent": self._user_agent}) as client:
                resp = client.get(url, params=params)
        except Exception as exc:
            common = classify_common_errors(exc)
            if common is not None:
                return False, common.message
            return False, truncate_error_message(exc)
        if resp.status_code in (401, 403):
            return False, "FRED rejected the API key."
        if resp.status_code == 429:
            return False, "FRED rate-limited the connection check."
        if resp.status_code == 400:
            return False, (
                f"FRED returned 400 for series_id={first!r}; check that the "
                "identifier exists in the FRED catalog."
            )
        if resp.status_code >= 400:
            return False, f"FRED returned HTTP {resp.status_code}."
        try:
            body = resp.json()
        except ValueError:
            return False, "FRED /series returned non-JSON body."
        seriess = body.get("seriess") if isinstance(body, dict) else None
        if not isinstance(seriess, list) or not seriess:
            return False, f"FRED returned no metadata for series_id={first!r}."
        return True, None

    def streams(self) -> list[Stream]:
        return [FREDSeriesStream(source=self, series_id=sid) for sid in self._series_ids]

    def materialized_source_path(self, stream: Stream) -> Optional[str]:
        del stream
        return f"fred:{self._output_table_name}"

    def finalize_sync(
        self,
        *,
        session_factory: Callable[[], "Session"],
        connector: Any,
        processed_document_ids: list[Any],
    ) -> dict[str, Any]:
        del processed_document_ids
        table = commit_tabular_table(
            session_factory=session_factory,
            connector=connector,
            rows=self._accumulator,
            display_name=self._output_table_name,
            source_path=f"fred:{self._output_table_name}",
            key_columns=["series_id", "date"],
        )
        self._accumulator.clear()
        if not table:
            return {}
        logger.info(
            "fred finalize_sync: connector=%s table=%s rows=%d mode=%s",
            connector.id,
            self._output_table_name,
            table["rows"],
            table["mode"],
        )
        return {"fred": {"tables": [table]}}

    @classmethod
    def spec(cls) -> ConfigSpec:
        return build_fred_spec(cls.connector_type)

    @staticmethod
    def categorize_error(exc: BaseException) -> ConnectorError:
        common = classify_common_errors(exc)
        if common is not None:
            return common
        if isinstance(exc, FREDConfigError):
            return ConnectorError.from_kind(
                ConnectorErrorKind.CONFIG_INVALID,
                message=truncate_error_message(exc),
            )
        if isinstance(exc, httpx.HTTPStatusError):
            return classify_http_status_error(
                exc,
                status_400=ConnectorErrorKind.CONFIG_INVALID,
                status_401=ConnectorErrorKind.AUTH_REVOKED,
                status_403=ConnectorErrorKind.AUTH_REVOKED,
            )
        if isinstance(exc, httpx.HTTPError):
            return ConnectorError.from_kind(
                ConnectorErrorKind.NETWORK,
                message=truncate_error_message(exc),
            )
        return ConnectorError.from_kind(
            ConnectorErrorKind.UNKNOWN,
            message=truncate_error_message(exc),
        )

    async def _fetch_series_metadata(
        self,
        client: httpx.AsyncClient,
        series_id: str,
    ) -> Optional[dict[str, Any]]:
        """Fetch one series's metadata; return None when FRED has no such series."""

        url = f"{_FRED_BASE}/series"
        params = {
            "series_id": series_id,
            "api_key": self._api_key,
            "file_type": "json",
        }
        resp = await async_httpx_request_with_retries(client, "GET", url, params=params)
        if _is_unknown_series(resp):
            self._skip_unknown_series(series_id)
            return None
        resp.raise_for_status()
        body = resp.json()
        seriess = body.get("seriess") if isinstance(body, dict) else None
        if not isinstance(seriess, list) or not seriess or not isinstance(seriess[0], dict):
            raise ValueError(f"FRED returned unexpected metadata for series {series_id}.")
        return seriess[0]

    def _skip_unknown_series(self, series_id: str) -> None:
        """Record a series FRED does not have, and fail if none are readable."""
        self.skipped_items.add(_SERIES_KIND, series_id, _SERIES_REASON)
        self.skipped_items.fail_if_all_skipped(self._series_ids, FREDConfigError)

    async def _fetch_observations(
        self,
        client: httpx.AsyncClient,
        series_id: str,
        observation_start: Optional[str],
    ) -> Optional[list[dict[str, Any]]]:
        """Fetch one series's observations; return None on per-series failure."""

        url = f"{_FRED_BASE}/series/observations"
        params: dict[str, str] = {
            "series_id": series_id,
            "api_key": self._api_key,
            "file_type": "json",
            "sort_order": "asc",
        }
        if observation_start:
            params["observation_start"] = observation_start
        resp = await async_httpx_request_with_retries(client, "GET", url, params=params)
        resp.raise_for_status()
        body = resp.json()
        obs = body.get("observations") if isinstance(body, dict) else None
        if not isinstance(obs, list):
            raise ValueError(f"FRED returned unexpected observations for series {series_id}.")
        return [o for o in obs if isinstance(o, dict)]


def _is_unknown_series(resp: httpx.Response) -> bool:
    """Whether FRED answered that the series does not exist.

    FRED also answers HTTP 400 for a bad API key or parameter, so the status
    alone does not say the series is missing. Its error message does.
    """
    if resp.status_code != 400:
        return False
    try:
        message = resp.json().get("error_message")
    except (ValueError, AttributeError):
        return False
    return isinstance(message, str) and "series does not exist" in message.lower()
