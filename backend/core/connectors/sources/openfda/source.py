"""Registered openFDA connector source."""

# mypy: ignore-errors

from __future__ import annotations

import asyncio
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
from backend.core.connectors.sources.http_retry import (
    async_httpx_request_with_retries,
    httpx_request_with_retries,
)
from backend.core.connectors.sources.openfda.config import (
    _COUNT_FIELDS,
    _DEFAULT_COUNT_LIMIT,
    _DEFAULT_DRUGS,
    _DEFAULT_DRUGSFDA_LIMIT,
    _DEFAULT_EVENT_SAMPLE_LIMIT,
    _DEFAULT_LABEL_LIMIT,
    _DEFAULT_OUTPUT_TABLE_PREFIX,
    _DEFAULT_REQUEST_DELAY_MS,
    _DEFAULT_TIMEOUT_SECONDS,
    _DEFAULT_USER_AGENT,
    _EVENT_ENDPOINT,
    _MAX_OPENFDA_LIMIT,
    _MAX_TIMEOUT_SECONDS,
    _MIN_TIMEOUT_SECONDS,
    _OPENFDA_API_BASE,
    OpenFDAConfigError,
    _coerce_count_fields,
    _coerce_drugs,
    _coerce_table_prefix,
    _search_for_drug,
    _table_display_name,
)
from backend.core.connectors.sources.openfda.records import _stringify
from backend.core.connectors.sources.openfda.stream import OpenFDADrugStream
from backend.core.connectors.sources.registry import SourceRegistry
from backend.core.connectors.sources.spec import SECRET_MARKER, ConfigSpec
from backend.core.connectors.sources.tabular_sync import commit_tabular_table

if TYPE_CHECKING:
    from sqlmodel import Session

logger = logging.getLogger(__name__)

_DRUG_KIND = "openFDA drug"
_DRUG_REASON = (
    "openFDA has no adverse event, label, or approval records matching this name. "
    "Check the spelling, or remove it from this connection's drugs."
)


@SourceRegistry.register
class OpenFDASource(Source):
    """openFDA drug safety and regulatory connector."""

    connector_type: ClassVar[str] = "openfda"
    OUTPUT_KINDS = ("tables",)
    SCOPE_FIELDS: ClassVar[list[str]] = ["drugs"]
    DEFAULT_ENTITY_MODEL = "latest_per_identity"

    @classmethod
    def predict_table_names(cls, config: dict[str, Any]) -> Optional[list[str]]:
        prefix = _coerce_table_prefix(config.get("output_table_prefix"))
        return [
            _table_display_name(prefix, "FAERS Count Facts"),
            _table_display_name(prefix, "FAERS Event Samples"),
            _table_display_name(prefix, "Label Snapshots"),
            _table_display_name(prefix, "DrugsFDA Submissions"),
        ]

    @classmethod
    def preview_output_kinds(cls, config: dict[str, Any]) -> tuple[SourceOutputKind, ...]:
        del config
        return ("tables",)

    def __init__(self, credentials: dict[str, Any], config: dict[str, Any]) -> None:
        super().__init__(credentials=credentials, config=config)
        self._drugs = _coerce_drugs(config.get("drugs"))
        self._count_fields = _coerce_count_fields(config.get("count_fields"))
        self._count_limit = coerce_int(
            config.get("count_limit_per_field"),
            field="count_limit_per_field",
            default=_DEFAULT_COUNT_LIMIT,
            minimum=1,
            maximum=_MAX_OPENFDA_LIMIT,
            error_class=OpenFDAConfigError,
        )
        self._event_sample_limit = coerce_int(
            config.get("sample_events_per_drug"),
            field="sample_events_per_drug",
            default=_DEFAULT_EVENT_SAMPLE_LIMIT,
            minimum=0,
            maximum=_MAX_OPENFDA_LIMIT,
            error_class=OpenFDAConfigError,
        )
        self._label_limit = coerce_int(
            config.get("label_limit_per_drug"),
            field="label_limit_per_drug",
            default=_DEFAULT_LABEL_LIMIT,
            minimum=0,
            maximum=_MAX_OPENFDA_LIMIT,
            error_class=OpenFDAConfigError,
        )
        self._drugsfda_limit = coerce_int(
            config.get("drugsfda_limit_per_drug"),
            field="drugsfda_limit_per_drug",
            default=_DEFAULT_DRUGSFDA_LIMIT,
            minimum=0,
            maximum=_MAX_OPENFDA_LIMIT,
            error_class=OpenFDAConfigError,
        )
        self._timeout_seconds = coerce_int(
            config.get("request_timeout_seconds"),
            field="request_timeout_seconds",
            default=_DEFAULT_TIMEOUT_SECONDS,
            minimum=_MIN_TIMEOUT_SECONDS,
            maximum=_MAX_TIMEOUT_SECONDS,
            error_class=OpenFDAConfigError,
        )
        self._request_delay_ms = coerce_int(
            config.get("request_delay_milliseconds"),
            field="request_delay_milliseconds",
            default=_DEFAULT_REQUEST_DELAY_MS,
            minimum=0,
            maximum=5000,
            error_class=OpenFDAConfigError,
        )
        self._output_table_prefix = _coerce_table_prefix(config.get("output_table_prefix"))
        raw_ua = config.get("user_agent")
        self._user_agent = (
            raw_ua.strip() if isinstance(raw_ua, str) and raw_ua.strip() else _DEFAULT_USER_AGENT
        )
        self._api_key = _stringify(credentials.get("api_key"))

        self._count_rows: list[dict[str, Any]] = []
        self._event_rows: list[dict[str, Any]] = []
        self._label_rows: list[dict[str, Any]] = []
        self._drugsfda_rows: list[dict[str, Any]] = []
        self._pending_state: dict[str, dict[str, Any]] = {}
        self._matched_drugs: set[str] = set()

    def __repr__(self) -> str:
        return f"<OpenFDASource drug_count={len(self._drugs)} prefix={self._output_table_prefix!r}>"

    def check_connection(self) -> tuple[bool, Optional[str]]:
        params = self._with_auth_params(
            {
                "search": _search_for_drug(self._drugs[0]),
                "count": _COUNT_FIELDS["reaction"]["field"],
                "limit": 1,
            }
        )
        try:
            with httpx.Client(timeout=15.0, headers={"User-Agent": self._user_agent}) as client:
                response = httpx_request_with_retries(
                    client,
                    "GET",
                    f"{_OPENFDA_API_BASE}{_EVENT_ENDPOINT}",
                    params=params,
                )
        except Exception as exc:
            common = classify_common_errors(exc)
            if common is not None:
                return False, common.message
            return False, truncate_error_message(exc)
        if response.status_code == 404:
            return False, f"openFDA returned no adverse-event records for {self._drugs[0]!r}."
        if response.status_code == 429:
            return False, "openFDA rate-limited the connection check."
        if response.status_code >= 400:
            return False, f"openFDA returned HTTP {response.status_code}."
        try:
            payload = response.json()
        except ValueError:
            return False, "openFDA returned a non-JSON response."
        if not isinstance(payload, dict) or not isinstance(payload.get("results"), list):
            return False, "openFDA response did not include a results array."
        return True, None

    def streams(self) -> list[Stream]:
        return [OpenFDADrugStream(source=self, drug=drug) for drug in self._drugs]

    def materialized_source_path(self, stream: Stream) -> Optional[str]:
        del stream
        return f"openfda:{self._output_table_prefix}"

    def finalize_sync(
        self,
        *,
        session_factory: Callable[[], "Session"],
        connector: Any,
        processed_document_ids: list[Any],
    ) -> dict[str, Any]:
        del processed_document_ids

        table_specs = [
            (
                "count_facts",
                _table_display_name(self._output_table_prefix, "FAERS Count Facts"),
                f"openfda:{self._output_table_prefix}:faers_count_facts",
                ["drug_query", "facet_key", "term"],
                self._count_rows,
            ),
            (
                "event_samples",
                _table_display_name(self._output_table_prefix, "FAERS Event Samples"),
                f"openfda:{self._output_table_prefix}:faers_event_samples",
                ["drug_query", "safety_report_id"],
                self._event_rows,
            ),
            (
                "label_snapshots",
                _table_display_name(self._output_table_prefix, "Label Snapshots"),
                f"openfda:{self._output_table_prefix}:label_snapshots",
                ["drug_query", "label_id"],
                self._label_rows,
            ),
            (
                "drugsfda_submissions",
                _table_display_name(self._output_table_prefix, "DrugsFDA Submissions"),
                f"openfda:{self._output_table_prefix}:drugsfda_submissions",
                [
                    "drug_query",
                    "application_number",
                    "submission_type",
                    "submission_number",
                    "document_key",
                ],
                self._drugsfda_rows,
            ),
        ]

        tables: list[dict[str, Any]] = []
        counts: dict[str, int] = {}
        for key, display_name, source_path, key_columns, rows in table_specs:
            summary = commit_tabular_table(
                session_factory=session_factory,
                connector=connector,
                rows=rows,
                display_name=display_name,
                source_path=source_path,
                key_columns=key_columns,
            )
            counts[key] = len(rows)
            if summary:
                summary["logical_name"] = key
                tables.append(summary)
            rows.clear()

        logger.info(
            "openfda finalize_sync: connector=%s tables=%d rows=%s",
            connector.id,
            len(tables),
            counts,
        )
        return {
            "openfda": {
                "drugs": list(self._drugs),
                "count_fields": list(self._count_fields),
                "tables": tables,
                "row_counts": counts,
            }
        }

    @classmethod
    def spec(cls) -> ConfigSpec:
        return ConfigSpec(
            connector_type=cls.connector_type,
            display_name="openFDA",
            documentation_url="https://open.fda.gov/apis/drug/",
            config_schema={
                "type": "object",
                "required": ["drugs"],
                "properties": {
                    "drugs": {
                        "type": "array",
                        "items": {"type": "string"},
                        "title": "Drug substances",
                        "description": (
                            "Drug substance names matched against "
                            "patient.drug.openfda.substance_name. Max 12."
                        ),
                        "default": _DEFAULT_DRUGS,
                    },
                    "count_fields": {
                        "type": "array",
                        "items": {"type": "string", "enum": list(_COUNT_FIELDS)},
                        "title": "FAERS count facets",
                        "description": (
                            "Grouped adverse-event count facets to materialize for each drug."
                        ),
                        "default": list(_COUNT_FIELDS),
                    },
                    "count_limit_per_field": {
                        "type": "integer",
                        "title": "Count rows per facet",
                        "description": (
                            "openFDA count queries return at most 1000 terms with an "
                            "API key. Unauthenticated runs are capped at 500."
                        ),
                        "default": _DEFAULT_COUNT_LIMIT,
                        "minimum": 1,
                        "maximum": _MAX_OPENFDA_LIMIT,
                    },
                    "sample_events_per_drug": {
                        "type": "integer",
                        "title": "Sample event records per drug",
                        "default": _DEFAULT_EVENT_SAMPLE_LIMIT,
                        "minimum": 0,
                        "maximum": _MAX_OPENFDA_LIMIT,
                    },
                    "label_limit_per_drug": {
                        "type": "integer",
                        "title": "Label records per drug",
                        "default": _DEFAULT_LABEL_LIMIT,
                        "minimum": 0,
                        "maximum": _MAX_OPENFDA_LIMIT,
                    },
                    "drugsfda_limit_per_drug": {
                        "type": "integer",
                        "title": "Drugs@FDA records per drug",
                        "default": _DEFAULT_DRUGSFDA_LIMIT,
                        "minimum": 0,
                        "maximum": _MAX_OPENFDA_LIMIT,
                    },
                    "output_table_prefix": {
                        "type": "string",
                        "title": "Output DataTable prefix",
                        "default": _DEFAULT_OUTPUT_TABLE_PREFIX,
                        "maxLength": 120,
                    },
                    "user_agent": {
                        "type": "string",
                        "title": "HTTP User-Agent",
                        "default": _DEFAULT_USER_AGENT,
                    },
                    "request_timeout_seconds": {
                        "type": "integer",
                        "title": "Per-request timeout (seconds)",
                        "default": _DEFAULT_TIMEOUT_SECONDS,
                        "minimum": _MIN_TIMEOUT_SECONDS,
                        "maximum": _MAX_TIMEOUT_SECONDS,
                    },
                    "request_delay_milliseconds": {
                        "type": "integer",
                        "title": "Delay between openFDA requests",
                        "description": (
                            "Sequential pacing that keeps unauthenticated runs "
                            "comfortably under openFDA per-minute limits."
                        ),
                        "default": _DEFAULT_REQUEST_DELAY_MS,
                        "minimum": 0,
                        "maximum": 5000,
                    },
                },
            },
            credentials_schema={
                "type": "object",
                "properties": {
                    "api_key": {
                        "type": "string",
                        "title": "openFDA API key",
                        "description": "Optional. Raises the daily quota for regular use.",
                        "format": "password",
                        SECRET_MARKER: True,
                    }
                },
            },
            features={
                "supports_check_connection": True,
                "supports_incremental": False,
                "default_state_mode": "internal",
                "trigger_modes": ["scheduled", "manual"],
                "default_sync_interval_minutes": 1440,
                "minimum_sync_interval_minutes": 60,
                "rate_limit_notes": (
                    "openFDA allows 240 requests/minute and 1,000 requests/day "
                    "per IP without an API key; an API key raises the daily cap."
                ),
            },
            handler_categories=[],
        )

    @staticmethod
    def categorize_error(exc: BaseException) -> ConnectorError:
        common = classify_common_errors(exc)
        if common is not None:
            return common
        if isinstance(exc, OpenFDAConfigError):
            return ConnectorError.from_kind(
                ConnectorErrorKind.CONFIG_INVALID,
                message=truncate_error_message(exc),
            )
        if isinstance(exc, httpx.HTTPStatusError):
            return classify_http_status_error(exc, status_400=ConnectorErrorKind.CONFIG_INVALID)
        if isinstance(exc, httpx.HTTPError):
            return ConnectorError.from_kind(
                ConnectorErrorKind.NETWORK,
                message=truncate_error_message(exc),
            )
        return ConnectorError.from_kind(
            ConnectorErrorKind.UNKNOWN,
            message=truncate_error_message(exc),
        )

    def _with_auth_params(self, params: dict[str, Any]) -> dict[str, Any]:
        if self._api_key:
            return {"api_key": self._api_key, **params}
        return params

    async def _delay_between_requests(self) -> None:
        if self._request_delay_ms > 0:
            await asyncio.sleep(self._request_delay_ms / 1000)

    async def _get_json(
        self,
        client: httpx.AsyncClient,
        endpoint: str,
        params: dict[str, Any],
        *,
        drug: str,
        purpose: str,
    ) -> Optional[dict[str, Any]]:
        response = await async_httpx_request_with_retries(
            client,
            "GET",
            f"{_OPENFDA_API_BASE}{endpoint}",
            params=self._with_auth_params(params),
        )
        if response.status_code == 404:
            logger.info("openfda: no %s matches for drug=%s", purpose, drug)
            return None
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, dict):
            raise ValueError(f"openFDA returned an unexpected {purpose} response for {drug}.")
        self._matched_drugs.add(drug)
        return payload

    def skip_drug_without_matches(self, drug: str) -> None:
        """Record a drug no openFDA query matched, and fail if none matched any.

        openFDA answers 404 when a query matches nothing, and a drug can
        legitimately match only some endpoints. Only a drug that matched none
        of them is skipped.
        """
        self.skipped_items.add(_DRUG_KIND, drug, _DRUG_REASON)
        self.skipped_items.fail_if_all_skipped(self._drugs, OpenFDAConfigError)
