"""Source implementation for Yahoo Finance market data."""

from __future__ import annotations

import logging
from typing import Any, ClassVar, Optional

import httpx

from backend.core.connectors.sources.base import Source, SourceOutputKind, Stream
from backend.core.connectors.sources.errors import (
    ConnectorError,
    ConnectorErrorKind,
    classify_common_errors,
    classify_http_status_error,
    truncate_error_message,
)
from backend.core.connectors.sources.http_retry import httpx_request_with_retries
from backend.core.connectors.sources.registry import SourceRegistry
from backend.core.connectors.sources.spec import ConfigSpec
from backend.core.connectors.sources.yahoo_finance.config import (
    _DAILY_OR_WIDER_INTERVALS,
    _USER_AGENT,
    _YAHOO_CHART_URL,
    YahooFinanceConfigError,
    _normalize_interval,
)
from backend.core.connectors.sources.yahoo_finance.spec import build_yahoo_finance_spec
from backend.core.connectors.sources.yahoo_finance.stream import YahooFinanceTickerStream

logger = logging.getLogger(__name__)

_TICKER_KIND = "Yahoo Finance ticker"
_TICKER_REASON = (
    "Yahoo Finance does not know this symbol, so it may be delisted or misspelled. "
    "Check the symbol, or remove it from this connection's tickers."
)


@SourceRegistry.register
class YahooFinanceSource(Source):
    """Yahoo Finance read-only source - public, no auth."""

    connector_type: ClassVar[str] = "yahoo_finance"
    OUTPUT_KINDS = ("tables",)
    SCOPE_FIELDS: ClassVar[list[str]] = ["tickers"]
    DEFAULT_ENTITY_MODEL = "time_series"

    @classmethod
    def predict_table_names(cls, config: dict[str, Any]) -> Optional[list[str]]:
        tickers = config.get("tickers") or []
        if not isinstance(tickers, list):
            return None
        return [str(t).strip().upper() for t in tickers if isinstance(t, str) and t.strip()]

    @classmethod
    def preview_output_kinds(cls, config: dict[str, Any]) -> tuple[SourceOutputKind, ...]:
        return ("tables",) if bool(config.get("materialize_tables", True)) else ("documents",)

    def __init__(self, credentials: dict[str, Any], config: dict[str, Any]) -> None:
        super().__init__(credentials, config)
        tickers = config.get("tickers") or []
        if not isinstance(tickers, list) or not tickers:
            raise YahooFinanceConfigError(
                "Yahoo Finance source requires config.tickers to be a "
                "non-empty list of symbols (e.g. ['AAPL', 'MSFT'])."
            )
        for t in tickers:
            if not isinstance(t, str) or not t:
                raise YahooFinanceConfigError(f"config.tickers contains non-string entry: {t!r}")
        self._tickers: list[str] = [t.upper() for t in tickers]
        self._interval = _normalize_interval(config.get("interval"))
        default_range = "3mo" if self._interval in _DAILY_OR_WIDER_INTERVALS else "5d"
        self._range: str = str(config.get("range") or default_range)
        self._materialize_tables: bool = bool(config.get("materialize_tables", True))
        self._accumulator: dict[str, list[dict[str, Any]]] = {}
        self._stream_meta: dict[str, dict[str, Any]] = {}

    def check_connection(self) -> tuple[bool, Optional[str]]:
        if not self._tickers:
            return False, "No tickers configured"
        try:
            with httpx.Client(timeout=10.0, headers={"User-Agent": _USER_AGENT}) as c:
                for ticker in self._tickers:
                    if self._ticker_exists(c, ticker):
                        return True, None
                    self.skipped_items.add(_TICKER_KIND, ticker, _TICKER_REASON)
        except Exception as exc:
            error = classify_common_errors(exc)
            if error is not None:
                return False, error.message
            return False, truncate_error_message(exc)
        return False, self.skipped_items.summary()

    def _ticker_exists(self, client: httpx.Client, ticker: str) -> bool:
        resp = httpx_request_with_retries(
            client,
            "GET",
            _YAHOO_CHART_URL.format(ticker=ticker),
            params={"range": "1d", "interval": self._interval},
        )
        if resp.status_code == 404:
            return False
        resp.raise_for_status()
        if "chart" not in resp.json():
            raise YahooFinanceConfigError("Unexpected Yahoo response shape")
        return True

    def skip_missing_ticker(self, ticker: str) -> None:
        """Record a ticker Yahoo does not know, and fail if none are readable."""
        self.skipped_items.add(_TICKER_KIND, ticker, _TICKER_REASON)
        self.skipped_items.fail_if_all_skipped(self._tickers, YahooFinanceConfigError)

    def streams(self) -> list[Stream]:
        return [YahooFinanceTickerStream(source=self, ticker=t) for t in self._tickers]

    def materialized_source_path(self, stream: Stream) -> Optional[str]:
        if not self._materialize_tables:
            return None
        return f"yahoo_finance:{stream.name}"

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

        from backend.core.connectors.sources.tabular_sync import commit_tabular_table

        out: dict[str, Any] = {"yahoo_finance": {"tables": []}}
        for stream_name, records in self._accumulator.items():
            if not records:
                continue
            meta = self._stream_meta.get(stream_name) or {}
            primary_key = meta.get("primary_key") or ["ticker", "date"]
            key_columns = [primary_key] if isinstance(primary_key, str) else list(primary_key)
            source_path = f"yahoo_finance:{stream_name}"
            summary = commit_tabular_table(
                session_factory=session_factory,
                connector=connector,
                rows=records,
                display_name=stream_name,
                source_path=source_path,
                key_columns=key_columns,
            )
            if summary:
                out["yahoo_finance"]["tables"].append(
                    {
                        **summary,
                        "ticker": meta.get("ticker") or stream_name,
                        "stream_name": stream_name,
                        "interval": meta.get("interval") or "1d",
                    }
                )

        self._accumulator.clear()
        self._stream_meta.clear()
        logger.info(
            "Yahoo Finance finalize_sync: connector=%s materialized %d tables",
            connector.id,
            len(out["yahoo_finance"]["tables"]),
        )
        return out

    @classmethod
    def spec(cls) -> ConfigSpec:
        return build_yahoo_finance_spec(cls.connector_type)

    @staticmethod
    def categorize_error(exc: BaseException) -> ConnectorError:
        common = classify_common_errors(exc)
        if common is not None:
            return common
        if isinstance(exc, YahooFinanceConfigError):
            return ConnectorError.from_kind(
                ConnectorErrorKind.CONFIG_INVALID,
                message=truncate_error_message(exc),
            )
        if isinstance(exc, httpx.HTTPStatusError):
            return classify_http_status_error(exc, status_404=ConnectorErrorKind.CONFIG_INVALID)
        if isinstance(exc, httpx.HTTPError):
            return ConnectorError.from_kind(
                ConnectorErrorKind.NETWORK,
                message=truncate_error_message(exc),
            )
        return ConnectorError.from_kind(
            ConnectorErrorKind.UNKNOWN,
            message=truncate_error_message(exc),
        )
