"""Generic connector for bounded public tabular datasets."""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import uuid
from collections import Counter
from collections.abc import Iterator
from dataclasses import asdict, dataclass, replace
from datetime import date, datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any, AsyncIterator, Callable, ClassVar, Optional
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit

import httpx

from backend.core.connectors.sources.base import (
    Source,
    SourceOutputKind,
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
from backend.core.connectors.sources.http_dataset import date_window
from backend.core.connectors.sources.http_dataset.auth import (
    DatasetAuth,
    DatasetAuthConfigError,
    build_dataset_auth,
)
from backend.core.connectors.sources.http_dataset.connection_probe import probe_dataset
from backend.core.connectors.sources.http_dataset.durable_pages import (
    DurablePageRuntime,
    plan_fingerprint,
)
from backend.core.connectors.sources.http_dataset.paging import (
    MAX_SWEEP_COMBINATIONS,
    PagingConfigError,
    RequestPlan,
    build_request,
    has_more,
    next_cursor,
    page_cap_exceeded_message,
    parse_pagination,
    parse_sweeps,
)
from backend.core.connectors.sources.http_dataset.records import (
    COLUMN_ORIENTATION,
    RECORD_ORIENTATIONS,
    ROW_ORIENTATION,
    SHEET_POSITION_COLUMN,
    HttpDatasetDataError,
    iter_records,
)
from backend.core.connectors.sources.http_dataset.refusal import BODY_LIMIT, refusal_error
from backend.core.connectors.sources.http_dataset.row_filter import (
    RowFilterConfigError,
    parse_row_filter,
)
from backend.core.connectors.sources.http_dataset.spec import (
    DEFAULT_MATERIALIZATION_BATCH_ROWS,
    FORMATS,
    MAX_MATERIALIZATION_BATCH_ROWS,
    REQUEST_PROFILES,
    TEXT_ENCODINGS,
    build_config_spec,
)
from backend.core.connectors.sources.http_dataset.transport import (
    BrowserCompatibleTransportError,
    fetch_browser_compatible,
)
from backend.core.connectors.sources.registry import SourceRegistry
from backend.core.connectors.sources.spec import ConfigSpec
from backend.core.connectors.sources.tabular_sync import commit_tabular_table
from backend.core.files.persistence import create_file_asset
from backend.core.io.http_body import aiter_bounded_body, bounded_request_headers
from backend.modules.web_corpus.url import UrlRejected, canonicalize_url
from backend.modules.web_corpus.url_safety import public_fetch_target_allowed

if TYPE_CHECKING:
    from sqlmodel import Session

# Formats whose rows can carry a nested value that flatten_columns could expand.
NESTING_FORMAT_SUFFIXES = ("json", "jsonl")
SOURCE_COLUMN_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
CSV_FORMATS = ("csv", "zip_csv", "gzip_csv")
MAX_CSV_HEADER_ROW = 10_000


class HttpDatasetConfigError(ValueError):
    """Invalid HTTP dataset connector configuration."""


def _string(config: dict[str, Any], key: str, *, required: bool = False) -> str:
    value = config.get(key)
    result = value.strip() if isinstance(value, str) else ""
    if required and not result:
        raise HttpDatasetConfigError(f"{key} is required")
    return result


def _strings(config: dict[str, Any], key: str) -> list[str]:
    value = config.get(key, [])
    if not isinstance(value, list) or any(
        not isinstance(item, str) or not item.strip() for item in value
    ):
        raise HttpDatasetConfigError(f"{key} must be an array of non-empty strings")
    return [item.strip() for item in value]


def _public_url(value: str) -> str:
    try:
        canonical = canonicalize_url(value)
    except UrlRejected as exc:
        raise HttpDatasetConfigError(f"dataset_url is invalid: {exc}") from exc
    allowed, reason = public_fetch_target_allowed(canonical)
    if not allowed:
        raise HttpDatasetConfigError(f"dataset_url is not a public fetch target: {reason}")
    return canonical.url


def _with_query(url: str, params: dict[str, Any]) -> str:
    """Merge sweep/page params into the URL's query string.

    Existing params are replaced rather than appended: a sweep over ``year``
    against a URL that already pins ``year=2021`` must send one value, not two.
    """
    parts = urlsplit(url)
    existing = dict(parse_qsl(parts.query, keep_blank_values=True))
    for key, value in params.items():
        existing[key] = (
            value
            if isinstance(value, str)
            else json.dumps(value, sort_keys=True)
            if isinstance(value, (dict, list))
            else str(value)
        )
    return _public_url(urlunsplit(parts._replace(query=urlencode(existing))))


def _sync_clock() -> datetime:
    """The sync time a ``date_window`` is resolved against."""
    return datetime.now(timezone.utc)


@dataclass(frozen=True)
class RequestTarget:
    """One paginated walk: a sweep combination, on one window date if any."""

    combination: tuple[Any, ...]
    day: date | None = None


def _combination_label(plan: RequestPlan, target: RequestTarget) -> str:
    """Human-readable identity of one request target, for error messages."""
    parts = [f"date={target.day.isoformat()}"] if target.day is not None else []
    parts.extend(
        f"{axis.param}=" + (value if isinstance(value, str) else json.dumps(value, sort_keys=True))
        for axis, value in zip(plan.sweeps, target.combination)
    )
    return ", ".join(parts) or "the dataset query"


def _page_filename(base: str, label: str, page_index: int) -> str:
    """Distinct archive filename per page so snapshots do not collide."""
    stem = Path(base).stem or "dataset"
    suffix = Path(base).suffix or ".bin"
    slug = re.sub(r"[^A-Za-z0-9]+", "-", label).strip("-").lower()[:60]
    return f"{stem}-{slug or 'page'}-p{page_index + 1}{suffix}"


def _budget_message(source: "HttpDatasetSource", remaining: int) -> str:
    return (
        "download exceeds max_download_bytes "
        f"({source._max_download_bytes}); this request had {remaining} bytes "
        "available. Raise max_download_bytes, reduce the upstream page size, "
        "or narrow the query."
    )


@dataclass
class FetchedPage:
    """One downloaded response, kept with the request that produced it.

    ``labels`` are the sweep values behind this page. They ride onto every row
    the page yields, because once pages from `keyword=artillery` and
    `keyword=energetics` land in one table there is otherwise no way to tell
    which query any given row answered.
    """

    body: bytes
    content_type: str
    page_index: int
    labels: dict[str, Any]
    filename: str


class HttpDatasetStream(Stream):
    state_mode = "internal"
    cursor_field: ClassVar[Optional[str]] = None
    emit_documents: ClassVar[bool] = False
    name: ClassVar[str] = "http_dataset"
    primary_key: ClassVar[list[str]] = []

    def __init__(self, source: "HttpDatasetSource") -> None:
        self._source = source
        self.primary_key = source._primary_key  # type: ignore[misc]
        self._should_cancel: Callable[[], bool] | None = None
        self._checkpoint_state: dict[str, Any] = {}

    def set_should_cancel(self, should_cancel: Optional[Callable[[], bool]]) -> None:
        self._should_cancel = should_cancel
        self._source._should_cancel = should_cancel

    def get_updated_state(
        self,
        current_stream_state: Optional[dict[str, Any]],
        latest_record_data: dict[str, Any],
    ) -> dict[str, Any]:
        del latest_record_data
        return dict(self._checkpoint_state or current_stream_state or {})

    async def read_records(
        self,
        sync_mode: SyncMode,
        stream_state: Optional[dict[str, Any]] = None,
    ) -> AsyncIterator[StreamRecord]:
        del sync_mode
        if self._source._durable_pages is not None:
            async for record in self._read_durable(stream_state):
                yield record
            return
        if self._source._request_profile == "browser_compatible":
            result = await asyncio.to_thread(
                fetch_browser_compatible,
                self._source._url,
                timeout=self._source._timeout,
                max_download_bytes=self._source._max_download_bytes,
                validate_url=_public_url,
                should_cancel=self._should_cancel,
                auth=self._source._auth,
            )
            if self._should_cancel and self._should_cancel():
                return
            self._source._content_type = result.content_type
            self._source._pages = [
                FetchedPage(
                    body=result.body,
                    content_type=result.content_type,
                    page_index=0,
                    labels={},
                    filename=self._source._snapshot_filename,
                )
            ]
        else:
            await self._download_all()
        if self._should_cancel and self._should_cancel():
            return
        for page in self._source._pages:
            for row in self._source._rows_in_page(page):
                self._source._processed_rows += 1
                yield StreamRecord(data=row)

    async def _read_durable(
        self,
        stream_state: Optional[dict[str, Any]],
    ) -> AsyncIterator[StreamRecord]:
        from backend.core.connectors.sources.http_dataset.durable_stream import (
            read_durable_records,
        )

        async for record in read_durable_records(self, stream_state):
            yield record

    async def _download_all(self) -> None:
        """Walk every request target (window date x sweep combination) to its end.

        Pages accumulate in ``_pages`` rather than streaming straight through,
        because materialization re-reads the downloaded bodies rather than the
        record stream. The aggregate byte budget is enforced across the whole
        walk, so a hundred-page sweep cannot quietly use a hundred times the
        memory a single download was allowed.
        """
        source = self._source
        plan = source._plan
        budget_remaining = source._max_download_bytes
        pages: list[FetchedPage] = []

        from lodge_egress import AsyncGuardedTransport

        async with httpx.AsyncClient(
            timeout=source._timeout,
            transport=AsyncGuardedTransport(),
            follow_redirects=False,
            trust_env=False,
        ) as client:
            for target in source._targets:
                labels = source._target_labels(target)
                label_text = _combination_label(plan, target)
                cursor: Any = None
                page_index = 0
                exhausted_naturally = False
                page_budget = range(plan.pagination.max_pages) if plan.pagination else range(1)
                for page_index in page_budget:
                    if self._should_cancel and self._should_cancel():
                        source._pages = pages
                        return
                    request = build_request(
                        plan,
                        base_body=source._body_for(target.day),
                        combination=target.combination,
                        page_index=page_index,
                        cursor=cursor,
                    )
                    try:
                        body, content_type, consumed = await self._download_one(
                            client,
                            request,
                            byte_budget=budget_remaining,
                            url=source._url_for(target.day),
                        )
                    except httpx.HTTPStatusError as exc:
                        if not source._skips_missing(exc, page_index):
                            raise
                        source._skipped_dates.append(str(target.day))
                        exhausted_naturally = True
                        break
                    budget_remaining -= consumed
                    page = FetchedPage(
                        body=body,
                        content_type=content_type,
                        page_index=page_index,
                        labels=labels,
                        filename=_page_filename(source._snapshot_filename, label_text, page_index),
                    )
                    source._content_type = content_type
                    if plan.pagination is None:
                        pages.append(page)
                        exhausted_naturally = True
                        break

                    row_count = source._count_rows(page)
                    if row_count:
                        pages.append(page)
                    payload = source._payload_envelope(body)
                    more = has_more(plan.pagination, payload)
                    nxt = next_cursor(plan.pagination, payload)
                    if (
                        more is False
                        or row_count == 0
                        or (plan.pagination.mode == "cursor" and nxt is None)
                    ):
                        # An empty page is the universal end-of-results signal
                        # for APIs that publish neither a cursor nor a flag.
                        exhausted_naturally = True
                        break
                    cursor = nxt
                else:
                    # Loop ran to max_pages. Only an error if the API still had
                    # more to give -- otherwise the cap simply matched the data.
                    exhausted_naturally = False

                if plan.pagination is not None and not exhausted_naturally:
                    raise HttpDatasetDataError(
                        page_cap_exceeded_message(plan.pagination, combination_label=label_text)
                    )
        source._pages = pages

    async def _download_one(
        self,
        client: httpx.AsyncClient,
        request_plan: Any,
        *,
        byte_budget: int,
        url: str | None = None,
    ) -> tuple[bytes, str, int]:
        source = self._source
        current_url = url or source._url
        auth = source._auth
        if request_plan.query_params:
            current_url = _with_query(current_url, request_plan.query_params)
        request_body = request_plan.body
        chunks: list[bytes] = []
        for redirect_count in range(6):
            # Auth is applied per hop against the *current* host, so a
            # redirect off the dataset host arrives with no credential.
            # The body rides only on the first hop. A 3xx means the server
            # redirected the request somewhere else, and replaying a POST
            # payload at an unvetted location is how a credentialed write
            # lands on the wrong host.
            request = client.build_request(
                source._method,
                auth.url_for(current_url),
                headers=bounded_request_headers(auth.headers_for(current_url)),
                json=(request_body if request_body is not None and redirect_count == 0 else None),
            )
            response = await client.send(request, stream=True)
            if response.is_redirect:
                location = response.headers.get("location")
                await response.aclose()
                if not location:
                    raise HttpDatasetDataError("redirect response omitted Location")
                if redirect_count == 5:
                    raise HttpDatasetDataError("dataset URL exceeded five redirects")
                current_url = _public_url(urljoin(current_url, location))
                continue
            if response.is_error:
                body = b""
                async for chunk in aiter_bounded_body(response, BODY_LIMIT):
                    body += chunk
                    if len(body) > BODY_LIMIT:
                        break
                await response.aclose()
                raise refusal_error(response, body, auth.redact)
            content_type = response.headers.get("content-type", "application/octet-stream")
            declared_size = response.headers.get("content-length")
            if declared_size and int(declared_size) > byte_budget:
                await response.aclose()
                raise HttpDatasetDataError(_budget_message(source, byte_budget))
            size = 0
            async for chunk in aiter_bounded_body(response, byte_budget):
                if self._should_cancel and self._should_cancel():
                    await response.aclose()
                    return b"", content_type, 0
                size += len(chunk)
                # Callers choose whether this is a per-response or remaining
                # aggregate budget. Durable pagination uses a per-response cap
                # because each page is committed and released before the next.
                if size > byte_budget:
                    await response.aclose()
                    raise HttpDatasetDataError(_budget_message(source, byte_budget))
                chunks.append(chunk)
            await response.aclose()
            return b"".join(chunks), content_type, size
        raise HttpDatasetDataError("dataset download did not produce a response")


@SourceRegistry.register
class HttpDatasetSource(Source):
    """Download one authoritative public dataset without source-specific code."""

    connector_type: ClassVar[str] = "http_dataset"
    OUTPUT_KINDS = ("tables",)
    SCOPE_FIELDS: ClassVar[list[str]] = ["dataset_url"]
    DEFAULT_ENTITY_MODEL = "row_per_entity"

    def __init__(self, credentials: dict[str, Any], config: dict[str, Any]) -> None:
        super().__init__(credentials, config)
        dataset_url = _string(config, "dataset_url", required=True)
        try:
            self._date_window = date_window.parse_date_window(config.get("date_window"))
        except date_window.DateWindowConfigError as exc:
            raise HttpDatasetConfigError(str(exc)) from exc
        self._window_dates = self._date_window.dates(_sync_clock()) if self._date_window else ()
        # A dated URL is a template. The template is the dataset's stable
        # identity (table source path, snapshot name); each date's URL is
        # validated as a public fetch target when it is rendered.
        self._url = dataset_url if self._date_window else _public_url(dataset_url)
        # Many authoritative public datasets are only reachable by POST with a
        # query body: USAspending's award search and bulk download both are.
        # A GET-only connector could not call them at all, and the 405 came
        # back as a "transient" failure, so the operator saw an endlessly
        # retrying sync rather than "this endpoint needs a POST body".
        self._method = (_string(config, "http_method") or "GET").strip().upper()
        if self._method not in {"GET", "POST"}:
            raise HttpDatasetConfigError(f"http_method must be GET or POST, got {self._method!r}")
        raw_body = config.get("request_body")
        if isinstance(raw_body, str) and raw_body.strip():
            try:
                raw_body = json.loads(raw_body)
            except json.JSONDecodeError as exc:
                raise HttpDatasetConfigError(f"request_body is not valid JSON: {exc}") from exc
        self._request_body = raw_body if isinstance(raw_body, (dict, list)) else None
        if self._method == "POST" and self._request_body is None:
            raise HttpDatasetConfigError(
                "http_method=POST requires request_body (a JSON object or array)"
            )
        # Outbound auth (optional): resolved once, scoped to the dataset host so a
        # cross-host redirect never re-sends the credential. Surfaced as a config
        # error so a missing key/field fails at setup, not on first request.
        try:
            self._auth: DatasetAuth = build_dataset_auth(
                config, credentials, dataset_url=self._url_for(self._first_window_date)
            )
        except DatasetAuthConfigError as exc:
            raise HttpDatasetConfigError(str(exc)) from exc
        self._format = _string(config, "data_format", required=True)
        if self._format not in FORMATS:
            raise HttpDatasetConfigError(f"data_format must be one of {', '.join(FORMATS)}")
        self._text_encoding = _string(config, "text_encoding") or "utf-8"
        if self._text_encoding not in TEXT_ENCODINGS:
            raise HttpDatasetConfigError(
                f"text_encoding must be one of {', '.join(TEXT_ENCODINGS)}"
            )
        self._table_name = _string(config, "output_table_name", required=True)
        self._primary_key = _strings(config, "primary_key")
        if not self._primary_key:
            raise HttpDatasetConfigError("primary_key must contain at least one column")
        self._required_columns = _strings(config, "required_columns")
        self._records_path = _string(config, "records_path") or None
        self._record_orientation = _string(config, "record_orientation") or ROW_ORIENTATION
        if self._record_orientation not in RECORD_ORIENTATIONS:
            raise HttpDatasetConfigError(
                f"record_orientation must be one of {', '.join(RECORD_ORIENTATIONS)}"
            )
        if self._record_orientation == COLUMN_ORIENTATION and not self._format.endswith("json"):
            # Columnar expansion reads one parsed JSON document. CSV and HTML
            # are already row-shaped, and JSONL is a row per line, so asking for
            # it there is a config mistake worth catching before a live fetch.
            raise HttpDatasetConfigError(
                f'record_orientation "{COLUMN_ORIENTATION}" requires a JSON data_format, '
                f"not {self._format}"
            )
        self._flatten_columns = _strings(config, "flatten_columns")
        duplicate_flatten = sorted(
            name for name, count in Counter(self._flatten_columns).items() if count > 1
        )
        if duplicate_flatten:
            raise HttpDatasetConfigError(
                f"flatten_columns names the same column twice: {', '.join(duplicate_flatten)}"
            )
        if self._flatten_columns and not self._format.endswith(NESTING_FORMAT_SUFFIXES):
            # Only JSON and JSONL carry nested values; CSV and HTML cells are
            # already scalar strings, so naming a column there is a mistake
            # worth catching before a live fetch rather than silently doing
            # nothing. Stated positively so a format added later has to opt in
            # rather than inheriting a silent no-op.
            raise HttpDatasetConfigError(
                f"flatten_columns needs a JSON or JSONL data_format, not {self._format}"
            )
        self._csv_header_row = int(config.get("csv_header_row") or 0)
        if not 0 <= self._csv_header_row <= MAX_CSV_HEADER_ROW:
            raise HttpDatasetConfigError(
                f"csv_header_row must be between 0 and {MAX_CSV_HEADER_ROW}"
            )
        if self._csv_header_row and self._format not in CSV_FORMATS:
            raise HttpDatasetConfigError(
                f"csv_header_row needs a CSV data_format, not {self._format}"
            )
        try:
            self._row_filter = parse_row_filter(config.get("row_filter"))
        except RowFilterConfigError as exc:
            raise HttpDatasetConfigError(str(exc)) from exc
        self._archive_member = _string(config, "archive_member") or None
        if self._format.startswith("zip_") and not self._archive_member:
            raise HttpDatasetConfigError("archive_member is required for ZIP datasets")
        self._source_row_number_column = _string(config, "source_row_number_column") or None
        if self._source_row_number_column and not SOURCE_COLUMN_RE.fullmatch(
            self._source_row_number_column
        ):
            raise HttpDatasetConfigError(
                "source_row_number_column must be a simple column identifier"
            )
        self._html_table_index = int(config.get("html_table_index", 0))
        if self._html_table_index < 0:
            raise HttpDatasetConfigError("html_table_index must be non-negative")
        self._max_download_bytes = int(config.get("max_download_bytes", 100_000_000))
        if not 1_024 <= self._max_download_bytes <= 1_000_000_000:
            raise HttpDatasetConfigError("max_download_bytes must be between 1024 and 1000000000")
        self._timeout = float(config.get("request_timeout_seconds", 120))
        if not 1 <= self._timeout <= 600:
            raise HttpDatasetConfigError("request_timeout_seconds must be between 1 and 600")
        self._materialization_batch_rows = int(
            config.get("materialization_batch_rows", DEFAULT_MATERIALIZATION_BATCH_ROWS)
        )
        if not 1_000 <= self._materialization_batch_rows <= MAX_MATERIALIZATION_BATCH_ROWS:
            raise HttpDatasetConfigError(
                "materialization_batch_rows must be between 1000 and 100000"
            )
        self._request_profile = _string(config, "request_profile") or "standard"
        if self._request_profile not in REQUEST_PROFILES:
            raise HttpDatasetConfigError(
                f"request_profile must be one of {', '.join(REQUEST_PROFILES)}"
            )
        configured_filename = _string(config, "snapshot_filename")
        self._snapshot_filename = (
            configured_filename
            or date_window.strip_placeholders(Path(urlsplit(self._url).path).name)
            or "dataset.bin"
        )
        # One request only ever reaches page 1. `pagination` walks a query to
        # its end; `parameter_sweep` runs that walk once per value of some
        # parameter, for APIs that cap a single query instead of paging past it.
        try:
            self._plan = RequestPlan(
                pagination=parse_pagination(config.get("pagination")),
                sweeps=parse_sweeps(config.get("parameter_sweep")),
            )
            # Surfaced now rather than mid-sync: the combination count is
            # knowable from config alone.
            self._plan.sweep_combinations()
        except PagingConfigError as exc:
            raise HttpDatasetConfigError(str(exc)) from exc
        self._targets = [
            RequestTarget(combination, day)
            for day in (self._window_dates or (None,))
            for combination in self._plan.sweep_combinations()
        ]
        self._validate_date_window()
        self._validate_plan_against_transport()
        self._skipped_dates: list[str] = []
        self._pages: list[FetchedPage] = []
        self._content_type = "application/octet-stream"
        self._should_cancel: Callable[[], bool] | None = None
        self._processed_rows = 0
        self._sync_idempotency_scope = uuid.uuid4().hex
        self._session_factory: Callable[[], Session] | None = None
        self._runtime_connector: Any = None
        self._durable_pages: DurablePageRuntime | None = None

    def bind_runtime(
        self,
        *,
        session_factory: Callable[[], Session],
        connector: Any,
    ) -> None:
        self._session_factory = session_factory
        self._runtime_connector = connector

    @property
    def _multi_request(self) -> bool:
        return self._plan.is_multi_request or self._date_window is not None

    @property
    def _first_window_date(self) -> date | None:
        return self._window_dates[0] if self._window_dates else None

    def _url_for(self, day: date | None) -> str:
        if day is None:
            return self._url
        return _public_url(date_window.render(self._url, day))

    def _body_for(self, day: date | None) -> Any:
        return self._request_body if day is None else date_window.render(self._request_body, day)

    def _target_labels(self, target: RequestTarget) -> dict[str, Any]:
        labels = self._plan.sweep_labels(target.combination)
        if target.day is not None and self._date_window and self._date_window.label:
            labels[self._date_window.label] = target.day.isoformat()
        return labels

    def _skips_missing(self, exc: httpx.HTTPStatusError, page_index: int) -> bool:
        """A date whose file is not published (yet) is skipped, not failed.

        Only the first request of a date qualifies: a later page vanishing
        mid-walk is a broken sync, not an unpublished file.
        """
        return (
            page_index == 0
            and self._date_window is not None
            and self._date_window.skips(exc.response.status_code)
        )

    def _validate_date_window(self) -> None:
        window = self._date_window
        if window is None:
            return
        if not date_window.has_placeholder(self._url) and not date_window.has_placeholder(
            self._request_body
        ):
            raise HttpDatasetConfigError(
                "date_window needs a {date} or {date:<strftime>} placeholder in "
                "dataset_url or request_body, e.g. .../{date:%Y%m%d}_report.csv"
            )
        if window.label and window.label in {axis.label for axis in self._plan.sweeps}:
            raise HttpDatasetConfigError(
                f"date_window.label {window.label!r} is also a parameter_sweep label"
            )
        if len(self._targets) > MAX_SWEEP_COMBINATIONS:
            raise HttpDatasetConfigError(
                f"date_window ({len(self._window_dates)} dates) times parameter_sweep "
                f"describes {len(self._targets)} request walks, above the limit of "
                f"{MAX_SWEEP_COMBINATIONS}. Narrow the window or the sweep values."
            )

    def bind_sync_job(self, job_id: Any) -> None:
        if not self._multi_request:
            return
        if self._session_factory is None or self._runtime_connector is None:
            raise RuntimeError("HTTP dataset runtime must be bound before its sync job")
        self._durable_pages = DurablePageRuntime(
            session_factory=self._session_factory,
            connector=self._runtime_connector,
            job_id=uuid.UUID(str(job_id)),
            stream_name=HttpDatasetStream.name,
            display_name=self._table_name,
            source_path=self._materialized_source_path,
            key_columns=self._primary_key,
            fingerprint=self._durable_plan_fingerprint(),
            combination_count=len(self._targets),
            batch_rows=self._materialization_batch_rows,
        )

    def reconcile_replayed_progress(
        self,
        prior_counts: tuple[int, int, int, int],
    ) -> tuple[int, int, int, int]:
        if self._durable_pages is None:
            return super().reconcile_replayed_progress(prior_counts)
        return self._durable_pages.reconcile_progress(prior_counts)

    def _durable_plan_fingerprint(self) -> str:
        return plan_fingerprint(
            {
                "dataset_url": self._url,
                "http_method": self._method,
                "request_body": self._request_body,
                "data_format": self._format,
                "text_encoding": self._text_encoding,
                "output_table_name": self._table_name,
                "primary_key": self._primary_key,
                "required_columns": self._required_columns,
                "records_path": self._records_path,
                "record_orientation": self._record_orientation,
                "flatten_columns": self._flatten_columns,
                "archive_member": self._archive_member,
                "source_row_number_column": self._source_row_number_column,
                "html_table_index": self._html_table_index,
                "materialization_batch_rows": self._materialization_batch_rows,
                "pagination": self.config.get("pagination"),
                "parameter_sweep": self.config.get("parameter_sweep"),
                # Added only when configured, so the fingerprint -- and any
                # in-flight checkpoint -- of every other connector is unchanged.
                **self._shaping_fingerprint(),
            }
        )

    def _shaping_fingerprint(self) -> dict[str, Any]:
        extra: dict[str, Any] = {}
        if self._date_window is not None:
            # The resolved dates, not just the offsets: a resume on a later
            # day covers different files, and must start over rather than
            # continue at an index that now points at another date.
            extra["date_window"] = {
                **asdict(self._date_window),
                "dates": [str(self._window_dates[0]), str(self._window_dates[-1])],
            }
        if self._csv_header_row:
            extra["csv_header_row"] = self._csv_header_row
        if self._row_filter is not None:
            extra["row_filter"] = self._row_filter.fingerprint()
        return extra

    def _validate_plan_against_transport(self) -> None:
        """Reject plans the transport cannot actually execute.

        Each of these would otherwise fail deep inside a live sync, after real
        requests, with an error that points at the response rather than at the
        config line that made it impossible.
        """
        plan = self._plan
        if not self._multi_request:
            return
        if self._request_profile == "browser_compatible":
            raise HttpDatasetConfigError(
                "pagination, parameter_sweep, and date_window require request_profile "
                "'standard'; the browser-compatible profile fetches a single "
                "document and cannot vary parameters per request."
            )
        targets_body = any(axis.location == "body_json" for axis in plan.sweeps) or (
            plan.pagination is not None and plan.pagination.location == "body_json"
        )
        if targets_body and not isinstance(self._request_body, dict):
            raise HttpDatasetConfigError(
                "a body_json parameter requires request_body to be a JSON object"
            )
        pagination = plan.pagination
        if pagination is None:
            return
        # Reading "is there another page" out of the response means parsing the
        # response. CSV and HTML carry no such envelope, so those signals are
        # only honest for JSON payloads.
        needs_envelope = pagination.mode == "cursor" or pagination.has_more_path is not None
        if needs_envelope and "json" not in self._format:
            raise HttpDatasetConfigError(
                "pagination.next_cursor_path and pagination.has_more_path read "
                f"the response envelope, which requires a JSON data_format "
                f"(got {self._format!r}). For {self._format!r}, page by "
                "'page_number' or 'offset' and let an empty page end the walk."
            )

    @classmethod
    def predict_table_names(cls, config: dict[str, Any]) -> Optional[list[str]]:
        name = config.get("output_table_name")
        return [name.strip()] if isinstance(name, str) and name.strip() else None

    @classmethod
    def preview_output_kinds(cls, config: dict[str, Any]) -> tuple[SourceOutputKind, ...]:
        del config
        return ("tables",)

    def streams(self) -> list[Stream]:
        return [HttpDatasetStream(self)]

    def _rows_in_page(
        self, page: FetchedPage, *, apply_filter: bool = True
    ) -> Iterator[dict[str, Any]]:
        """Parse one page, stamping the sweep values that produced it.

        ``apply_filter=False`` reads the page as published, for deciding
        whether a paged walk has ended: a page whose rows are all filtered
        out is not the empty page that means "no more results".
        """
        for row in iter_records(
            page.body,
            data_format=self._format,
            records_path=self._records_path,
            archive_member=self._archive_member,
            required_columns=self._required_columns,
            primary_key=self._primary_key,
            source_row_number_column=self._source_row_number_column,
            html_table_index=self._html_table_index,
            max_uncompressed_bytes=self._max_download_bytes,
            text_encoding=self._text_encoding,
            record_orientation=self._record_orientation,
            flatten_columns=self._flatten_columns,
            csv_header_row=self._csv_header_row,
            row_filter=self._row_filter if apply_filter else None,
            # Labels are written under the operator's chosen column names, and
            # never overwrite a column the payload already carries -- the
            # source's own value is the authoritative one.
            labels=page.labels,
            file_name=page.filename,
        ):
            yield row

    def _count_rows(self, page: FetchedPage) -> int:
        """Row count for one page, used to detect the end of a paged walk.

        A parse failure here is not swallowed: a page that cannot be read is a
        broken sync, not an empty result set that should end the loop quietly.
        """
        return sum(1 for _ in self._rows_in_page(page, apply_filter=False))

    def _page_has_filtered_rows(self, page: FetchedPage) -> bool:
        """Whether a page that yielded no kept rows still held source rows."""
        if self._row_filter is None:
            return False
        return next(self._rows_in_page(page, apply_filter=False), None) is not None

    def _payload_envelope(self, body: bytes) -> Any:
        """The page's JSON envelope, for reading cursor / has-more fields.

        Returns None for payloads that are not JSON objects. Config validation
        already refuses envelope-reading pagination on non-JSON formats, so
        reaching here with unparseable bytes means the server sent something
        other than what the connector was configured to expect -- treated as
        "no paging metadata" and left to the empty-page signal.
        """
        try:
            parsed = json.loads(body.decode(self._text_encoding, errors="replace"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            return None
        return parsed if isinstance(parsed, dict) else None

    def _row_batches(self, *, batch_size: int | None = None) -> Iterator[list[dict[str, Any]]]:
        if not self._pages:
            return
        effective_batch_size = batch_size or self._materialization_batch_rows
        batch: list[dict[str, Any]] = []
        for page in self._pages:
            for row in self._rows_in_page(page):
                batch.append(row)
                if len(batch) >= effective_batch_size:
                    self._raise_if_cancelled()
                    yield batch
                    batch = []
        if batch:
            self._raise_if_cancelled()
            yield batch

    def _raise_if_cancelled(self) -> None:
        if self._should_cancel is None or not self._should_cancel():
            return
        from backend.core.connectors.runtime.stream_reader_errors import SyncCancelledError

        raise SyncCancelledError(processed_so_far=self._processed_rows)

    def materialized_source_path(self, stream: Stream) -> Optional[str]:
        del stream
        return self._materialized_source_path

    @property
    def _materialized_source_path(self) -> str:
        return f"http_dataset:{hashlib.sha256(self._url.encode()).hexdigest()}"

    def check_connection(self) -> tuple[bool, Optional[str]]:
        error = self.connection_error()
        return (True, None) if error is None else (False, error.message)

    def connection_error(self) -> ConnectorError | None:
        """Probe the dataset once and classify a failure (sign-in, address,
        network) the same way a sync failure is classified."""
        browser_compatible = self._request_profile == "browser_compatible"
        try:
            probe_dataset(
                # A dated feed probes its oldest window date, the one most
                # likely to be published already.
                self._url if browser_compatible else self._url_for(self._first_window_date),
                auth=self._auth,
                browser_compatible=browser_compatible,
                timeout=self._timeout,
                max_download_bytes=self._max_download_bytes,
                validate_url=_public_url,
            )
        except httpx.HTTPStatusError as exc:
            # With missing="skip" an unpublished file is a normal sync outcome,
            # so the host answering 404 for it is a working connection.
            if self._skips_missing(exc, 0):
                return None
            return self.categorize_error(exc)
        except Exception as exc:
            # categorize_error redacts any query-param credential the error
            # echoed via the URL.
            return self.categorize_error(exc)
        return None

    def finalize_sync(
        self,
        *,
        session_factory: Callable[[], "Session"],
        connector: Any,
        processed_document_ids: list[Any],
    ) -> dict[str, Any]:
        del processed_document_ids
        if self._durable_pages is not None:
            checkpoint = self._durable_pages.checkpoint
            if checkpoint is None or not checkpoint.complete:
                raise RuntimeError(
                    "Paginated HTTP dataset finalized before its checkpoint completed"
                )
            table = self._durable_pages.summary()
            if checkpoint.batches > 1 and table.get("id"):
                from backend.workers.ingest import compact_datatable_actor

                compact_datatable_actor.send(datatable_id=table["id"])
            return {
                "http_dataset": {
                    "tables": [table] if table else [],
                    "snapshot_file_ids": [],
                    "pages": checkpoint.pages,
                    "rows": checkpoint.rows,
                    "resumable": True,
                    **self._skipped_summary(list(checkpoint.skipped)),
                }
            }
        from backend.core.connectors.sources.tabular_sync import TabularCommitSummary

        table_summary = TabularCommitSummary(display_name=self._table_name)
        source_path = self.materialized_source_path(self.streams()[0]) or self._url
        for batch in self._row_batches():
            summary = commit_tabular_table(
                session_factory=session_factory,
                connector=connector,
                rows=batch,
                display_name=self._table_name,
                source_path=source_path,
                key_columns=self._primary_key,
                write_mode="upsert",
                idempotency_scope=self._sync_idempotency_scope,
                enqueue_compaction=False,
                lodge_columns=frozenset({SHEET_POSITION_COLUMN}),
            )
            table_summary.add(summary, reason="rows")
        table = table_summary.as_dict()
        if table_summary.batches > 1 and table_summary.id is not None:
            from backend.workers.ingest import compact_datatable_actor

            compact_datatable_actor.send(datatable_id=table_summary.id)
        # Single-request datasets retain their one downloaded source file.
        # Multi-request datasets commit page-by-page above and deliberately do
        # not create one visible FileAsset per API page.
        snapshot_ids: list[str] = []
        if self._pages:
            with session_factory() as session:
                for page in self._pages:
                    asset = create_file_asset(
                        session,
                        project_id=connector.project_id,
                        tenant_id=connector.tenant_id,
                        created_by=None,
                        data=page.body,
                        filename=page.filename,
                        content_type=page.content_type,
                        name=f"{self._table_name} source snapshot",
                        metadata={
                            "source_url": self._url,
                            "connector_config_id": str(connector.id),
                            "text_encoding": self._text_encoding,
                            "page_index": page.page_index,
                            "sweep_values": page.labels,
                        },
                    )
                    snapshot_ids.append(str(asset.id))
                session.commit()
        row_count = table_summary.rows
        page_count = len(self._pages)
        self._pages = []
        return {
            "http_dataset": {
                "tables": [table] if table else [],
                "snapshot_file_ids": snapshot_ids,
                "pages": page_count,
                "rows": row_count,
                **self._skipped_summary(self._skipped_dates),
            }
        }

    def _skipped_summary(self, skipped: list[str]) -> dict[str, Any]:
        """Window dates whose file was not published, for the sync record."""
        return {"skipped_dates": skipped} if self._date_window is not None else {}

    @classmethod
    def spec(cls) -> ConfigSpec:
        return build_config_spec(cls.connector_type)

    def categorize_error(self, exc: BaseException) -> ConnectorError:  # type: ignore[override]
        # Overrides the base @staticmethod as an instance method: every runtime
        # caller invokes it instance-bound (``source.categorize_error(exc)`` in
        # jobs/dispatch.py; only other connectors' tests call it unbound), so the
        # instance ``self`` is always supplied. We need instance state (self._auth)
        # to redact any query-param credential the underlying error may have echoed
        # via the URL (e.g. an httpx 401 string or a curl_cffi error), so the key
        # never lands in the persisted ``last_error`` or logs on the sync path --
        # not only the check-connection path.
        error = self._classify_error(exc)
        if error.message is None:
            return error
        return replace(error, message=self._auth.redact(error.message))

    @staticmethod
    def _classify_error(exc: BaseException) -> ConnectorError:
        common = classify_common_errors(exc)
        if common is not None:
            return common
        if isinstance(exc, (HttpDatasetConfigError, HttpDatasetDataError, UrlRejected)):
            return ConnectorError.from_kind(
                ConnectorErrorKind.CONFIG_INVALID, message=truncate_error_message(exc)
            )
        if isinstance(exc, httpx.HTTPStatusError):
            # 401/403 are terminal: no amount of backoff fixes a credential the
            # server rejected. Without these they fell through to UNKNOWN, which
            # is non-terminal, so an authenticated dataset with bad or expired
            # credentials burned the whole retry budget and then reported
            # "unknown" instead of naming the auth failure.
            # Every other 4xx is terminal for the same reason. A 4xx is the
            # server saying the REQUEST is wrong, and the request does not
            # change between attempts. A dataset URL pointed at a POST-only
            # endpoint returned 405 on every try, fell through to UNKNOWN,
            # and spent the full retry budget describing itself as
            # "Retrying connector after transient failure" -- so the operator
            # and the agent both waited on a request that could never succeed
            # instead of being told to fix the URL. 408 and 429 stay
            # retryable: those are the two 4xx codes that mean "try again".
            return classify_http_status_error(
                exc,
                status_401=ConnectorErrorKind.AUTH_REVOKED,
                status_403=ConnectorErrorKind.PERMISSION_DRIFT,
                status_404=ConnectorErrorKind.CONFIG_INVALID,
                extra_4xx_overrides={408: ConnectorErrorKind.NETWORK},
                default_4xx=ConnectorErrorKind.CONFIG_INVALID,
            )
        if isinstance(exc, httpx.HTTPError):
            return ConnectorError.from_kind(
                ConnectorErrorKind.NETWORK, message=truncate_error_message(exc)
            )
        if isinstance(exc, BrowserCompatibleTransportError):
            return ConnectorError.from_kind(
                ConnectorErrorKind.NETWORK, message=truncate_error_message(exc)
            )
        return ConnectorError.from_kind(
            ConnectorErrorKind.UNKNOWN, message=truncate_error_message(exc)
        )
