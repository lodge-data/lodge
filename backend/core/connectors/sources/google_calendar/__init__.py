"""Google Calendar events as one keyed Lodge table, read incrementally.

The first sync of each calendar lists every event, including recently
deleted ones, and keeps Google's sync token. Later syncs send that token and
receive only changes; cancelled events arrive with ``status = cancelled``.
When Google expires a token (HTTP 410) the calendar is listed in full again,
and every event the table still shows as active but Google no longer lists
is marked cancelled, because its deletion can no longer be observed.
"""

from __future__ import annotations

import asyncio
from typing import Any, Callable

from backend.core.connectors.providers.google_calendar.client import (
    GoogleCalendarClient,
    GoogleCalendarError,
)
from backend.core.connectors.providers.http import ProviderError
from backend.core.connectors.providers.signed_documents import flat_row
from backend.core.connectors.sources.base import Source, Stream, StreamRecord, SyncMode
from backend.core.connectors.sources.errors import ConnectorError
from backend.core.connectors.sources.google_errors import (
    google_error_reasons,
    is_google_rate_limited,
)
from backend.core.connectors.sources.registry import SourceRegistry
from backend.core.connectors.sources.spec import ConfigSpec, SetupGuide
from backend.core.connectors.sources.tabular_sync import commit_tabular_table

CHECK_FIXES = {
    401: "Google signed this connection out. Select Reconnect and sign in to Google again.",
    403: "Google refused access. If you unticked the calendar permissions when signing in, "
    "select Reconnect and allow them. Otherwise ask your Lodge administrator to turn on the "
    "Google Calendar API for Lodge's Google app.",
}
EVENTS_PATH = "google_calendar:events"
CALENDARS_PATH = "google_calendar:calendars"
SKIPPED_KIND = "Google calendar"
SKIPPED_REASON = (
    "It was deleted, or the signed-in account can no longer see it. Share it again, "
    "or remove it from this connection's calendars."
)
# A 403 with one of these reasons is about the whole account or its quota, not
# one calendar, so it still fails the sync.
#: 403 reasons that refuse the whole account, not one calendar.
ACCOUNT_WIDE_REASONS = frozenset({"accessNotConfigured", "insufficientPermissions"})


def calendar_unreadable(exc: GoogleCalendarError) -> bool:
    """Whether Google refused this one calendar because it is gone or not visible.

    A 403 that is a quota or an account-wide refusal is not about the calendar.
    """
    if exc.status_code == 404:
        return True
    if exc.status_code != 403 or is_google_rate_limited(exc.response):
        return False
    return not ACCOUNT_WIDE_REASONS.intersection(google_error_reasons(exc.response))


def stored_names(row: dict[str, Any]) -> dict[str, Any]:
    """The row under the table's stored column names, so rows read back from the
    table and rows fresh from Google land in the same columns of one commit."""
    from backend.core.tables.ingestion.core import sanitize_and_deduplicate_columns

    return dict(zip(sanitize_and_deduplicate_columns(list(row)), row.values(), strict=True))


def active_rows_missing(
    session_factory: Callable[[], Any], connector: Any, calendar_id: str, seen: set[str]
) -> list[dict[str, Any]]:
    """Rows the table shows as active on a calendar that a full listing no longer has."""
    from sqlmodel import select

    from backend.core.tables.duckdb.single import query_datatable
    from backend.models.tables.data_tables import DataTable

    with session_factory() as session:
        table = session.exec(
            select(DataTable).where(
                DataTable.project_id == connector.project_id,
                DataTable.connector_config_id == connector.id,
                DataTable.source_path == EVENTS_PATH,
                DataTable.archived_at.is_(None),  # type: ignore[union-attr]
            )
        ).first()
        if table is None or table.live_transaction_id is None:
            return []
        result = query_datatable(
            session,
            table,
            "SELECT * FROM dt WHERE calendar_id = ? AND coalesce(status, '') <> 'cancelled'",
            params=[calendar_id],
        )
    return [
        {**row, "status": "cancelled", "removed_after_full_resync": True}
        for row in result.rows
        if str(row.get("id")) not in seen
    ]


@SourceRegistry.register
class GoogleCalendarSource(Source):
    connector_type = "google_calendar"
    OUTPUT_KINDS = ("tables",)
    SCOPE_FIELDS = ["calendar_ids"]
    DEFAULT_ENTITY_MODEL = "row_per_entity"

    def __init__(self, credentials: dict[str, Any], config: dict[str, Any]) -> None:
        super().__init__(credentials, config)
        calendar_ids = config.get("calendar_ids", [])
        if not isinstance(calendar_ids, list) or any(
            not isinstance(value, str) or not value.strip() for value in calendar_ids
        ):
            raise ValueError("Choose calendars by their Google Calendar IDs.")
        self.calendar_ids = list(dict.fromkeys(calendar_ids))
        self.actor_id = credentials.get("__lodge_actor_id")
        self.background = bool(credentials.get("__lodge_background"))
        self.client: GoogleCalendarClient | None = None
        self.cancel: Callable[[], bool] | None = None
        self.events: list[dict[str, Any]] = []
        self.calendars: list[dict[str, Any]] = []
        self._session_factory: Any = None
        self._connector: Any = None

    def bind_runtime(self, *, session_factory: Any, connector: Any) -> None:
        self._session_factory, self._connector = session_factory, connector
        self.client = GoogleCalendarClient(
            session_factory=session_factory,
            connector_id=connector.id,
            project_id=connector.project_id,
            tenant_id=connector.tenant_id,
            actor_id=self.actor_id,
            background=self.background,
        )

    def set_cancel_checker(self, checker: Callable[[], bool] | None) -> None:
        self.cancel = checker

    def check_cancelled(self) -> None:
        if self.cancel is not None and self.cancel():
            raise GoogleCalendarError("Google Calendar sync cancelled.")

    def runtime(self) -> GoogleCalendarClient:
        if self.client is None:
            raise GoogleCalendarError("Google Calendar connection runtime is unavailable.")
        return self.client

    def check_connection(self) -> tuple[bool, str | None]:
        try:
            self.runtime().primary_calendar_id()
        except GoogleCalendarError as exc:
            return False, exc.explained(CHECK_FIXES)
        return True, None

    def selected_calendars(self) -> list[dict[str, Any]]:
        """The chosen calendars' list entries; every listed calendar when none is chosen."""
        client = self.runtime()
        listed: list[dict[str, Any]] = []
        token: str | None = None
        while True:
            self.check_cancelled()
            page = client.calendar_page(token)
            listed.extend(page["items"])
            token = page.get("nextPageToken")
            if not token:
                break
        if not self.calendar_ids:
            return listed
        by_id = {item["id"]: item for item in listed}
        for value in self.calendar_ids:
            if value not in by_id:
                self.skipped_items.add(SKIPPED_KIND, value, SKIPPED_REASON)
        self.skipped_items.fail_if_all_skipped(
            self.calendar_ids, lambda summary: GoogleCalendarError(summary, status_code=404)
        )
        return [by_id[value] for value in self.calendar_ids if value in by_id]

    def streams(self) -> list[Stream]:
        return [CalendarEventStream(self)]

    def materialized_source_path(self, stream: Stream) -> str:
        return EVENTS_PATH

    def finalize_sync(
        self, *, session_factory: Any, connector: Any, processed_document_ids: list[Any]
    ) -> dict[str, Any]:
        tables = []
        for rows, label, path, keys in (
            (self.calendars, "calendars", CALENDARS_PATH, ["id"]),
            (
                [stored_names(row) for row in self.events],
                "events",
                EVENTS_PATH,
                ["calendar_id", "id"],
            ),
        ):
            if rows:
                self.check_cancelled()
                tables.append(
                    commit_tabular_table(
                        session_factory=session_factory,
                        connector=connector,
                        rows=rows,
                        display_name=f"Google Calendar {label}",
                        source_path=path,
                        key_columns=keys,
                    )
                )
        self.events, self.calendars = [], []
        return {self.connector_type: {"tables": tables}}

    def categorize_error(self, exc: BaseException) -> ConnectorError:  # type: ignore[override]
        if isinstance(exc, ProviderError):
            return exc.connector_error()
        return Source.categorize_error(exc)

    @classmethod
    def predict_table_names(cls, config: dict[str, Any]) -> list[str]:
        return ["Google Calendar calendars", "Google Calendar events"]

    @classmethod
    def spec(cls) -> ConfigSpec:
        return ConfigSpec(
            connector_type=cls.connector_type,
            display_name="Google Calendar",
            documentation_url="https://developers.google.com/calendar/api/guides/sync",
            supports_oauth=True,
            oauth_provider_key="google_calendar",
            config_schema={
                "type": "object",
                "properties": {
                    "calendar_ids": {
                        "type": "array",
                        "title": "Calendars",
                        "items": {"type": "string"},
                        "description": "Calendars to read. Leave empty to read every calendar "
                        "on the account's calendar list.",
                    },
                },
            },
            features={"supports_incremental": True, "trigger_modes": ["scheduled", "manual"]},
            setup_guide=SetupGuide(
                console_url="https://calendar.google.com/",
                console_label="Open Google Calendar",
                steps=[
                    "Use the Google account that owns or can edit the calendars you want. "
                    "Calendars shared with that account appear too.",
                    "Select Connect with Google below and choose that account on Google's "
                    "sign-in page.",
                    "Select Allow on Google's permission page so Lodge can see your calendar "
                    "list and read and edit events.",
                    "Pick the calendars to read, such as a team calendar. Leave the list "
                    "empty to read every calendar on the account.",
                    "Choose who can use the connection and tick the Event actions you want "
                    "Lodge to do, such as creating, changing, or cancelling an event.",
                    "Connect. Lodge brings in events now and keeps them current on its "
                    "schedule, so there is nothing to set up inside Google Calendar.",
                ],
            ),
        )


class CalendarEventStream(Stream):
    """Changed events per calendar, resuming from each calendar's sync token."""

    name = "events"
    primary_key = ["calendar_id", "id"]
    state_mode = "internal"
    emit_documents = False

    def __init__(self, source: GoogleCalendarSource) -> None:
        self.source = source
        self.tokens: dict[str, str] = {}

    async def read_records(self, sync_mode: SyncMode, stream_state: dict | None = None):
        source = self.source
        calendars = await asyncio.to_thread(source.selected_calendars)
        stored = (stream_state or {}).get("sync_tokens") or {}
        self.tokens = {}
        self.refusal: GoogleCalendarError | None = None
        for calendar in calendars:
            source.calendars.append(flat_row(calendar))
            calendar_id = calendar["id"]
            rows = await self._read_calendar(calendar_id, stored.get(calendar_id))
            for row in rows:
                yield StreamRecord(data=row)
        self._fail_when_nothing_was_read(calendars)

    def _fail_when_nothing_was_read(self, calendars: list[dict[str, Any]]) -> None:
        source = self.source
        configured = source.calendar_ids or [calendar["id"] for calendar in calendars]
        refusal = self.refusal
        if refusal is None:
            return
        source.skipped_items.fail_if_all_skipped(
            configured,
            lambda summary: GoogleCalendarError(
                summary, status_code=refusal.status_code, response=refusal.response
            ),
        )

    async def _read_calendar(self, calendar_id: str, sync_token: str | None):
        """The calendar's changed events; none when Google says it is gone or not visible.

        Rows already synced from a skipped calendar stay in the table, and its
        stored sync token stays too, so it resumes if access comes back.
        """
        try:
            return await self._read_rows(calendar_id, sync_token)
        except GoogleCalendarError as exc:
            if not calendar_unreadable(exc):
                raise
            self.source.skipped_items.add(SKIPPED_KIND, calendar_id, SKIPPED_REASON)
            self.refusal = exc
            return []

    async def _read_rows(self, calendar_id: str, sync_token: str | None):
        source = self.source
        client = source.runtime()
        try:
            return await self._pages(client, calendar_id, sync_token)
        except GoogleCalendarError as exc:
            if exc.status_code != 410 or sync_token is None:
                raise
        rows = await self._pages(client, calendar_id, None)
        removed = await asyncio.to_thread(
            active_rows_missing,
            source._session_factory,
            source._connector,
            calendar_id,
            {str(row["id"]) for row in rows},
        )
        source.events.extend(removed)
        return rows + removed

    async def _pages(self, client: GoogleCalendarClient, calendar_id: str, sync_token: str | None):
        source = self.source
        rows: list[dict[str, Any]] = []
        page_token: str | None = None
        while True:
            source.check_cancelled()
            page = await asyncio.to_thread(
                client.event_page, calendar_id, sync_token=sync_token, page_token=page_token
            )
            rows.extend(flat_row(event, calendar_id=calendar_id) for event in page["items"])
            page_token = page.get("nextPageToken")
            if page_token:
                continue
            if not page.get("nextSyncToken"):
                raise GoogleCalendarError("Google Calendar did not return a sync token.")
            self.tokens[calendar_id] = page["nextSyncToken"]
            source.events.extend(rows)
            return rows

    def get_updated_state(self, current_stream_state, latest_record_data):
        tokens = dict((current_stream_state or {}).get("sync_tokens") or {})
        tokens.update(self.tokens)
        return {"sync_tokens": tokens}
