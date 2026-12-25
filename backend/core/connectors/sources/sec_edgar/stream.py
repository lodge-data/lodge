"""SEC EDGAR CIK stream implementation."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, AsyncIterator, ClassVar, Optional

import httpx

from backend.core.connectors.sources.base import StateMode, Stream, StreamRecord, SyncMode
from backend.core.connectors.sources.sec_edgar.records import (
    _row_from_filing,
    _stringify,
    _zip_filings_block,
)

if TYPE_CHECKING:
    from backend.core.connectors.sources.sec_edgar.source import SECEDGARSource


class SECEDGARCIKStream(Stream):
    """One stream per configured CIK."""

    state_mode: ClassVar[StateMode] = "internal"
    cursor_field: ClassVar[Optional[str]] = "filing_date"
    emit_documents: ClassVar[bool] = False

    def __init__(self, *, source: SECEDGARSource, cik: str) -> None:
        self._source = source
        self._cik = cik
        self.name = cik  # type: ignore[misc]
        self.primary_key = ["cik", "accession_number"]  # type: ignore[misc]

    async def read_records(
        self,
        sync_mode: SyncMode,
        stream_state: Optional[dict[str, Any]] = None,
    ) -> AsyncIterator[StreamRecord]:
        del sync_mode
        prior_cursor: Optional[str] = (stream_state or {}).get("latest_filing_date")

        async with httpx.AsyncClient(
            timeout=self._source._timeout_seconds,
            headers={
                "User-Agent": self._source._user_agent,
                "Accept": "application/json",
            },
        ) as client:
            body = await self._source._fetch_submissions(client, self._cik)
            if body is None:
                return

            company_name = _stringify(body.get("name"))
            tickers = body.get("tickers")
            primary_ticker: Optional[str] = None
            if isinstance(tickers, list) and tickers:
                if isinstance(tickers[0], str) and tickers[0].strip():
                    primary_ticker = tickers[0].strip()

            filings = body.get("filings")
            recent = filings.get("recent") if isinstance(filings, dict) else None
            if not isinstance(recent, dict):
                return
            zipped = _zip_filings_block(recent)
            synced_at = datetime.now(timezone.utc).isoformat()

            allowed_types = set(self._source._filing_types) if self._source._filing_types else None
            latest_seen = prior_cursor
            emitted = 0

            for filing in zipped:
                if emitted >= self._source._max_filings_per_cik:
                    break
                form = filing.get("form")
                if allowed_types is not None and (
                    not isinstance(form, str) or form.upper() not in allowed_types
                ):
                    continue
                filing_date = filing.get("filingDate")
                if (
                    prior_cursor is not None
                    and isinstance(filing_date, str)
                    and filing_date <= prior_cursor
                ):
                    continue
                row = _row_from_filing(
                    cik=self._cik,
                    company_name=company_name,
                    ticker=primary_ticker,
                    filing=filing,
                    synced_at=synced_at,
                )
                if row is None:
                    continue
                self._source._accumulator.append(row)
                emitted += 1
                if isinstance(filing_date, str) and (
                    latest_seen is None or filing_date > latest_seen
                ):
                    latest_seen = filing_date
                    self._source._pending_state[self._cik] = {"latest_filing_date": latest_seen}
                yield StreamRecord(data=row, file_info=None)

    def get_updated_state(
        self,
        current_stream_state: Optional[dict[str, Any]],
        latest_record_data: dict[str, Any],
    ) -> dict[str, Any]:
        del latest_record_data
        pending = self._source._pending_state.get(self._cik)
        if pending is None:
            return current_stream_state or {}
        return pending
