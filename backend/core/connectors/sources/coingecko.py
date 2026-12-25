"""CoinGecko public-API connector source.

Pulls cryptocurrency price history (price, market cap, total volume)
for an allowlisted set of coins via CoinGecko's public REST API at
``api.coingecko.com/api/v3/coins/{coin_id}/market_chart``. No auth,
no key. Each coin gets its own ``Stream``; daily price/market_cap/
volume points become rows in a per-coin DataTable when
``materialize_tables`` is set (default True for this source).

Connector coverage:

- True REST API with no SDK dependency.
- Continuous time-series data exercises the cursor-based
  incremental sync pattern: first sync pulls ``days`` of history,
  subsequent syncs pull "since last cursor".
- Composite key ``[coin_id, timestamp]`` exercises the multi-
  column key path.
- Public-tier windows are constrained to values the no-key endpoint
  serves reliably.

The shared tabular accumulator + finalize_sync pattern is reused
wholesale. The only coingecko-specific code is the record-fetching loop.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, AsyncIterator, ClassVar, Optional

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

logger = logging.getLogger(__name__)

_COIN_KIND = "CoinGecko coin"
_COIN_REASON = (
    "CoinGecko does not list this coin id, so it may be delisted, renamed, or misspelled. "
    "Check the id on coingecko.com, or remove it from this connection's coin ids."
)
_COINGECKO_BASE = "https://api.coingecko.com/api/v3"
_USER_AGENT = "Mozilla/5.0 (compatible; LodgeConnectorBot/1.0; +https://lodgelabs.ai)"
# Windows the keyless public tier actually serves. Empirically 1-180 return
# 200; 365 and "max" are Pro/Enterprise-only and come back 401/429 on the
# no-key endpoint (which the connector then surfaces as a misleading
# "auth_revoked"). The spec offers only these so the UI can't pick a broken
# value; `_normalize_days` still tolerates the legacy Pro windows below.
_SUPPORTED_DAYS = ("1", "7", "14", "30", "90", "180")
# Largest window the keyless tier serves (daily granularity above 90 days).
_KEYLESS_MAX_DAYS = "180"
# Pro-only windows the old enum wrongly offered as free. We keep accepting
# them for backward compatibility with configs saved before the ceiling was
# known, but clamp them down to the largest keyless window rather than fail
# the sync with a confusing auth error.
_LEGACY_PRO_DAYS = frozenset({"365", "max"})
_DAYS_ERROR = "config.days must be one of 1, 7, 14, 30, 90, or 180."


class CoinGeckoConfigError(ValueError):
    """Operator-supplied config is missing required fields."""


def _normalize_days(value: Any) -> str:
    if value is None:
        return "30"
    if isinstance(value, bool):
        raise CoinGeckoConfigError(_DAYS_ERROR)
    if isinstance(value, int):
        normalized = str(value)
    elif isinstance(value, str):
        normalized = value.strip().lower()
    else:
        raise CoinGeckoConfigError(_DAYS_ERROR)
    if normalized in _LEGACY_PRO_DAYS:
        logger.warning(
            "CoinGecko days=%s is Pro-only on the keyless public tier; "
            "clamping to %s (the largest free window) to avoid a 401/429.",
            normalized,
            _KEYLESS_MAX_DAYS,
        )
        return _KEYLESS_MAX_DAYS
    if normalized not in _SUPPORTED_DAYS:
        raise CoinGeckoConfigError(_DAYS_ERROR)
    return normalized


@SourceRegistry.register
class CoinGeckoSource(Source):
    """CoinGecko read-only source — public, no auth.

    ``config`` keys:
    - ``coin_ids`` (list[str], required, non-empty): allowlist of coin
      ids (CoinGecko's slug, not ticker — e.g. ``"bitcoin"``,
      ``"ethereum"``, NOT ``"BTC"``).
    - ``vs_currency`` (str, default ``"usd"``): quote currency.
    - ``days`` (str, default ``"30"``): how far back the FIRST
      sync pulls. The keyless public tier supports ``"1"``, ``"7"``,
      ``"14"``, ``"30"``, ``"90"``, and ``"180"``. Pro-only windows
      (``"365"``, ``"max"``) are clamped down to ``"180"`` instead of
      failing the sync, and integer configs are normalized for
      compatibility. Subsequent syncs respect the cursor.
    - ``materialize_tables`` (bool, default True).

    No credentials.
    """

    connector_type: ClassVar[str] = "coingecko"
    OUTPUT_KINDS = ("tables",)
    SCOPE_FIELDS: ClassVar[list[str]] = ["coin_ids"]
    # market_chart returns one row per (coin_id, timestamp) -- each row
    # is a price observation, not a canonical entity. The right ontology
    # shape is one entity per coin_id with price as a time-series
    # property pointing back at the DataTable. Type annotation omitted
    # so the base-class ClassVar's Literal[...] constraint governs --
    # a typo here would still pass mypy under the looser str | None.
    DEFAULT_ENTITY_MODEL = "time_series"

    @classmethod
    def predict_table_names(cls, config: dict[str, Any]) -> Optional[list[str]]:
        coin_ids = config.get("coin_ids") or []
        if not isinstance(coin_ids, list):
            return None
        return [str(c).strip().lower() for c in coin_ids if isinstance(c, str) and c.strip()]

    @classmethod
    def preview_output_kinds(cls, config: dict[str, Any]) -> tuple[SourceOutputKind, ...]:
        return ("tables",) if bool(config.get("materialize_tables", True)) else ("documents",)

    def __init__(self, credentials: dict[str, Any], config: dict[str, Any]) -> None:
        super().__init__(credentials, config)
        coin_ids = config.get("coin_ids") or []
        if not isinstance(coin_ids, list) or not coin_ids:
            raise CoinGeckoConfigError(
                "CoinGecko source requires config.coin_ids to be a non-"
                "empty list of coin slugs (e.g. ['bitcoin', 'ethereum'])."
            )
        for c in coin_ids:
            if not isinstance(c, str) or not c:
                raise CoinGeckoConfigError(f"config.coin_ids contains non-string entry: {c!r}")
        self._coin_ids: list[str] = [c.lower() for c in coin_ids]
        self._vs_currency: str = str(config.get("vs_currency") or "usd").lower()
        self._days = _normalize_days(config.get("days"))
        self._materialize_tables: bool = bool(config.get("materialize_tables", True))
        self._accumulator: dict[str, list[dict[str, Any]]] = {}
        self._stream_meta: dict[str, dict[str, Any]] = {}

    def check_connection(self) -> tuple[bool, Optional[str]]:
        """Cheap probe: GET /ping returns 200 OK with a body when
        the API is reachable. Doesn't validate that the configured
        coin ids exist — those surface at first sync as 404 per
        coin (we tolerate per-coin failures in read_records)."""
        try:
            with httpx.Client(timeout=10.0, headers={"User-Agent": _USER_AGENT}) as c:
                resp = httpx_request_with_retries(c, "GET", f"{_COINGECKO_BASE}/ping")
                resp.raise_for_status()
        except Exception as exc:
            error = classify_common_errors(exc)
            if error is not None:
                return False, error.message
            return False, truncate_error_message(exc)
        return True, None

    def skip_missing_coin(self, coin_id: str) -> None:
        """Record a coin CoinGecko does not list, and fail if none are readable."""
        self.skipped_items.add(_COIN_KIND, coin_id, _COIN_REASON)
        self.skipped_items.fail_if_all_skipped(self._coin_ids, CoinGeckoConfigError)

    def streams(self) -> list[Stream]:
        return [CoinGeckoCoinStream(source=self, coin_id=cid) for cid in self._coin_ids]

    def materialized_source_path(self, stream: Stream) -> Optional[str]:
        if not self._materialize_tables:
            return None
        return f"coingecko:{stream.name}"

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
        from sqlmodel import col, select

        from backend.core.tables.ingestion.core import (
            build_schema_snapshot,
            create_table_from_dataframe,
        )
        from backend.core.tables.transactions import commit_upsert
        from backend.models.tables.data_tables import DataTable

        out: dict[str, Any] = {"coingecko": {"tables": []}}
        for stream_name, records in self._accumulator.items():
            if not records:
                continue
            df = pd.DataFrame(records)
            meta = self._stream_meta.get(stream_name) or {}
            primary_key = meta.get("primary_key") or ["coin_id", "timestamp"]
            key_columns = [primary_key] if isinstance(primary_key, str) else list(primary_key)
            source_path = f"coingecko:{stream_name}"

            with session_factory() as session:
                existing = session.scalars(
                    select(DataTable).where(
                        DataTable.connector_config_id == connector.id,
                        DataTable.source_path == source_path,
                        col(DataTable.archived_at).is_(None),
                    )
                ).first()

                schema_snapshot = build_schema_snapshot(df)

                if existing is None or existing.live_transaction_id is None:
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
                        dt.pk_columns = key_columns
                        session.add(dt)
                    session.commit()
                    out["coingecko"]["tables"].append(
                        {
                            "coin_id": stream_name,
                            "id": str(dt.id),
                            "rows": len(df),
                            "mode": "snapshot",
                        }
                    )
                else:
                    idem = (
                        f"sync:{connector.id}:{stream_name}:"
                        f"{datetime.now(timezone.utc).isoformat()}"
                    )
                    commit_upsert(
                        session,
                        datatable_id=existing.id,
                        df=df,
                        schema_snapshot=schema_snapshot,
                        key_columns=key_columns,
                        idempotency_key=idem,
                        message=f"coingecko sync stream={stream_name}",
                    )
                    session.commit()
                    out["coingecko"]["tables"].append(
                        {
                            "coin_id": stream_name,
                            "id": str(existing.id),
                            "rows": len(df),
                            "mode": "upsert",
                        }
                    )

        self._accumulator.clear()
        self._stream_meta.clear()
        logger.info(
            "CoinGecko finalize_sync: connector=%s materialized %d tables",
            connector.id,
            len(out["coingecko"]["tables"]),
        )
        return out

    @classmethod
    def spec(cls) -> ConfigSpec:
        return ConfigSpec(
            connector_type=cls.connector_type,
            display_name="CoinGecko",
            documentation_url="https://docs.coingecko.com/v3.0.1/reference/coins-id-market-chart",
            config_schema={
                "type": "object",
                "required": ["coin_ids"],
                "properties": {
                    "coin_ids": {
                        "type": "array",
                        "items": {"type": "string"},
                        "title": "Coin IDs",
                        "description": (
                            "CoinGecko coin slugs (e.g. 'bitcoin', "
                            "'ethereum'). Note: this is the slug, NOT "
                            "the ticker symbol."
                        ),
                    },
                    "vs_currency": {
                        "type": "string",
                        "default": "usd",
                        "title": "Quote currency",
                        "description": "ISO currency code (usd, eur, gbp, jpy, ...).",
                    },
                    "days": {
                        "type": "string",
                        "enum": list(_SUPPORTED_DAYS),
                        "default": "30",
                        "title": "Initial window (days)",
                        "description": (
                            "How far back the first sync fetches. The "
                            "keyless public tier accepts 1, 7, 14, 30, "
                            "90, or 180 (365/max are Pro-only)."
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
                "supports_incremental": True,
                "default_state_mode": "internal",
                "trigger_modes": ["scheduled", "manual"],
                "default_sync_interval_minutes": 15,
                "minimum_sync_interval_minutes": 5,
                "tight_polling_creates_new_rows": True,
                "rate_limit_notes": (
                    "CoinGecko market_chart is polling-based and fetches the configured "
                    "window before cursor filtering; use days=1 for tight live-ish tests."
                ),
            },
            handler_categories=[],
        )

    @staticmethod
    def categorize_error(exc: BaseException) -> ConnectorError:
        common = classify_common_errors(exc)
        if common is not None:
            return common
        if isinstance(exc, CoinGeckoConfigError):
            return ConnectorError.from_kind(
                ConnectorErrorKind.CONFIG_INVALID,
                message=truncate_error_message(exc),
            )
        if isinstance(exc, httpx.HTTPStatusError):
            # We clamp known Pro-only `days` windows before they hit the
            # wire, so a 401/403 here now usually means the shared keyless
            # demo pool is being throttled by CoinGecko rather than a bad
            # config. AUTH_REVOKED conveys "the upstream said no" without
            # misleading the operator about their config shape; 429 is
            # handled as RATE_LIMITED by classify_http_status_error's
            # default. 400/404 ARE config issues (unsupported `days`
            # value, missing coin slug). Other 4xx falls through to UNKNOWN.
            return classify_http_status_error(
                exc,
                status_400=ConnectorErrorKind.CONFIG_INVALID,
                status_401=ConnectorErrorKind.AUTH_REVOKED,
                status_403=ConnectorErrorKind.AUTH_REVOKED,
                status_404=ConnectorErrorKind.CONFIG_INVALID,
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


class CoinGeckoCoinStream(Stream):
    """One stream per coin. CoinGecko's market_chart endpoint
    returns three parallel arrays (prices, market_caps,
    total_volumes) — each entry is ``[unix_ms, value]``. We zip
    them by timestamp into per-day records.

    Cursor: ``timestamp`` (unix milliseconds, integer). On
    incremental syncs we skip records whose timestamp is <= the
    last seen one. CoinGecko doesn't accept a server-side ``from``
    parameter on the free tier, so the filter happens client-side
    after the fetch — a small over-fetch but bounded by ``days``.
    """

    state_mode: ClassVar[StateMode] = "internal"

    def __init__(self, *, source: CoinGeckoSource, coin_id: str) -> None:
        self._source = source
        self._coin_id = coin_id
        self.name = coin_id  # type: ignore[misc]
        self.primary_key = ["coin_id", "timestamp"]  # type: ignore[misc]
        self.cursor_field = "timestamp"  # type: ignore[misc]
        # Tabular-only when materialize_tables is on (default). Stops
        # the artifacts gallery from filling up with one Document per
        # hourly price tick — rows live in the bound DataTable instead.
        self.emit_documents = not source._materialize_tables  # type: ignore[misc]

    async def read_records(
        self,
        sync_mode: SyncMode,
        stream_state: Optional[dict[str, Any]] = None,
    ) -> AsyncIterator[StreamRecord]:
        del sync_mode
        last_ts: Optional[int] = (stream_state or {}).get("timestamp")

        materialize = self._source._materialize_tables
        if materialize:
            self._source._accumulator.setdefault(self._coin_id, [])
            self._source._stream_meta[self._coin_id] = {
                "primary_key": ["coin_id", "timestamp"],
                "cursor_field": "timestamp",
                "coin_id": self._coin_id,
            }

        params = {
            "vs_currency": self._source._vs_currency,
            "days": str(self._source._days),
        }
        url = f"{_COINGECKO_BASE}/coins/{self._coin_id}/market_chart"
        async with httpx.AsyncClient(timeout=20.0, headers={"User-Agent": _USER_AGENT}) as client:
            resp = await async_httpx_request_with_retries(client, "GET", url, params=params)
            if resp.status_code == 404:
                self._source.skip_missing_coin(self._coin_id)
                return
            resp.raise_for_status()
            payload = resp.json()

        prices = payload.get("prices") or []
        market_caps = payload.get("market_caps") or []
        volumes = payload.get("total_volumes") or []

        # Index market_caps + volumes by timestamp for O(1) lookup
        # — CoinGecko returns them aligned but defensive matching
        # tolerates a single-row offset between the three arrays.
        cap_by_ts = {int(t): v for t, v in market_caps}
        vol_by_ts = {int(t): v for t, v in volumes}

        for ts_ms, price in prices:
            ts = int(ts_ms)
            if last_ts is not None and ts <= last_ts:
                continue
            iso_ts = datetime.fromtimestamp(ts / 1000.0, tz=timezone.utc).isoformat()
            row = {
                "coin_id": self._coin_id,
                "timestamp": ts,
                "datetime": iso_ts,
                "vs_currency": self._source._vs_currency,
                "price": price,
                "market_cap": cap_by_ts.get(ts),
                "total_volume": vol_by_ts.get(ts),
            }
            if materialize:
                self._source._accumulator[self._coin_id].append(row)
            yield StreamRecord(data=row, file_info=None)

    def get_updated_state(
        self,
        current_stream_state: Optional[dict[str, Any]],
        latest_record_data: dict[str, Any],
    ) -> dict[str, Any]:
        ts = latest_record_data.get("timestamp")
        if ts is None:
            return dict(current_stream_state or {})
        return {"timestamp": int(ts)}
