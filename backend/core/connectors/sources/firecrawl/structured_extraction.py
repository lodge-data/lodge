"""Schema-driven Firecrawl extraction into validated tabular rows."""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlparse

import httpx
import jsonschema

from backend.core.connectors.sources.firecrawl.config import (
    FIRECRAWL_DEFAULT_BASE_URL,
    FirecrawlConfigError,
    _safe_error,
)
from backend.core.connectors.sources.http_retry import async_httpx_request_with_retries

_EXTRACT_ENDPOINT = "/v2/scrape"
_MAX_SCHEMA_BYTES = 64 * 1024
_MAX_PROMPT_CHARS = 4_000
_MAX_RECORDS_PER_PAGE = 10_000
_DEFAULT_RECORDS_FIELD = "records"
_PROVENANCE_COLUMNS = (
    "lodge_source_url",
    "lodge_retrieved_at",
    "lodge_record_index",
    "lodge_extraction_status",
    "lodge_extraction_error",
)
_SCALAR_TYPES = frozenset({"string", "number", "integer", "boolean", "null"})


@dataclass(frozen=True)
class ExtractionContract:
    schema: dict[str, Any]
    records_field: str
    item_schema: dict[str, Any]
    columns: tuple[str, ...]


def parse_extraction_contract(
    raw_schema: Any,
    *,
    records_field: Any = _DEFAULT_RECORDS_FIELD,
) -> ExtractionContract:
    field = str(records_field or _DEFAULT_RECORDS_FIELD).strip()
    if not field:
        raise FirecrawlConfigError("config.extraction_records_field must not be blank.")
    schema = _parse_schema(raw_schema)
    if _contains_schema_reference(schema):
        raise FirecrawlConfigError(
            "config.extraction_schema cannot contain $ref or $dynamicRef; "
            "the table contract must be self-contained."
        )
    try:
        jsonschema.Draft202012Validator.check_schema(schema)
    except jsonschema.SchemaError as exc:
        raise FirecrawlConfigError(
            f"config.extraction_schema is not valid JSON Schema: {exc.message}"
        ) from exc
    if schema.get("type") != "object":
        raise FirecrawlConfigError("config.extraction_schema must describe an object.")
    properties = schema.get("properties")
    records_schema = properties.get(field) if isinstance(properties, dict) else None
    if not isinstance(records_schema, dict) or records_schema.get("type") != "array":
        raise FirecrawlConfigError(
            f"config.extraction_schema.properties.{field} must describe an array."
        )
    item_schema = records_schema.get("items")
    if not isinstance(item_schema, dict) or item_schema.get("type") != "object":
        raise FirecrawlConfigError(
            f"config.extraction_schema.properties.{field}.items must describe an object."
        )
    item_properties = item_schema.get("properties")
    if not isinstance(item_properties, dict) or not item_properties:
        raise FirecrawlConfigError("The extraction record schema must declare table columns.")
    reserved = sorted(set(item_properties).intersection(_PROVENANCE_COLUMNS))
    if reserved:
        raise FirecrawlConfigError(
            f"Extraction columns use Lodge-reserved provenance names: {', '.join(reserved)}."
        )
    for name, definition in item_properties.items():
        if not isinstance(name, str) or not name.strip():
            raise FirecrawlConfigError("Extraction column names must be non-empty strings.")
        if not isinstance(definition, dict) or not _is_scalar_column(definition):
            raise FirecrawlConfigError(
                f"Extraction column {name!r} must be a scalar string, number, "
                "integer, boolean, nullable scalar, or enum."
            )
    return ExtractionContract(
        schema=schema,
        records_field=field,
        item_schema=item_schema,
        columns=tuple(item_properties),
    )


def coerce_extraction_prompt(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise FirecrawlConfigError("config.extraction_prompt must be a string.")
    prompt = value.strip()
    if not prompt:
        return None
    if len(prompt) > _MAX_PROMPT_CHARS:
        raise FirecrawlConfigError(
            f"config.extraction_prompt must be {_MAX_PROMPT_CHARS:,} characters or fewer."
        )
    return prompt


def coerce_extraction_key_columns(
    value: Any,
    *,
    contract: ExtractionContract,
) -> list[str]:
    if value is None:
        return ["lodge_source_url", "lodge_record_index"]
    if not isinstance(value, list) or not value:
        raise FirecrawlConfigError(
            "config.extraction_key_columns must be a non-empty list when provided."
        )
    allowed = set(contract.columns).union(_PROVENANCE_COLUMNS)
    columns: list[str] = []
    for raw in value:
        name = str(raw).strip()
        if not name or name not in allowed:
            raise FirecrawlConfigError(
                f"config.extraction_key_columns contains unknown column {raw!r}."
            )
        if name not in columns:
            columns.append(name)
    return columns


async def refuse_platform_extraction(source: Any) -> None:
    """Refuse before a run when extraction would use Lodge's own model account.

    Lodge's crawler runs structured extraction on Lodge's model account, so a
    customer-only tenant may extract only through its own Firecrawl endpoint:
    https, public addresses only (the custom-provider SSRF check), and not
    resolving to any address Lodge's crawler resolves to. Matching on resolved
    addresses, not the URL text, catches another spelling, case or IP of the
    same host. Plain scraping is unaffected.
    """
    from backend.modules.metering.customer_ai import AINotConfiguredError

    problem = await asyncio.to_thread(_customer_only_extraction_problem, source._base_url)
    if problem is not None:
        raise AINotConfiguredError(
            "web extraction",
            "Structured extraction runs an AI model, so it needs your own Firecrawl "
            f"endpoint ({problem}). Plain scraping still works without one.",
        )


def _customer_only_extraction_problem(base_url: str) -> str | None:
    from backend.modules.metering.customer_ai import ambient_customer_only_tenant

    if ambient_customer_only_tenant() is None:
        return None
    return customer_extraction_endpoint_problem(base_url)


def customer_extraction_endpoint_problem(base_url: str) -> str | None:
    """Why a customer-only tenant may not extract through ``base_url``, or None."""
    from backend.core.llm.providers import is_safe_provider_url

    ok, reason = is_safe_provider_url("custom", base_url)
    if not ok:
        return reason
    if _resolved_addresses(base_url) & _resolved_addresses(FIRECRAWL_DEFAULT_BASE_URL):
        return "this is Lodge's own crawler"
    return None


def _resolved_addresses(url: str) -> set[str]:
    from lodge_egress import resolve_addresses

    host = (urlparse(url).hostname or "").rstrip(".").lower()
    if not host:
        return set()
    try:
        return set(resolve_addresses(host)) | {host}
    except UnicodeError:
        return {host}


async def extract_one(
    source: Any,
    client: httpx.AsyncClient,
    url: str,
) -> list[dict[str, Any]]:
    contract: ExtractionContract = source._extraction_contract
    fetched_at = datetime.now(timezone.utc).isoformat()
    json_format: dict[str, Any] = {
        "type": "json",
        "schema": contract.schema,
    }
    if source._extraction_prompt:
        json_format["prompt"] = source._extraction_prompt
    payload = {
        "url": url,
        "formats": [json_format],
        "onlyMainContent": source._only_main_content,
    }
    endpoint = f"{source._base_url}{_EXTRACT_ENDPOINT}"
    response = await async_httpx_request_with_retries(
        client,
        "POST",
        endpoint,
        json=payload,
    )
    if response.status_code in (401, 403):
        response.raise_for_status()
    if response.status_code >= 400:
        return [
            extraction_error_row(
                contract,
                url=url,
                fetched_at=fetched_at,
                error=f"Firecrawl HTTP {response.status_code}: {response.text[:200]}",
            )
        ]
    body = response.json() if response.content else {}
    if not isinstance(body, dict) or not body.get("success", False):
        error = body.get("error") if isinstance(body, dict) else None
        return [
            extraction_error_row(
                contract,
                url=url,
                fetched_at=fetched_at,
                error=str(error or "Firecrawl returned success=false"),
            )
        ]
    data = body.get("data")
    payload_json = data.get("json") if isinstance(data, dict) else None
    return validated_extraction_rows(
        contract,
        payload_json,
        url=url,
        fetched_at=fetched_at,
    )


def _schema_repair_hint(exc: jsonschema.ValidationError) -> str:
    """Name the repair for the failure that actually happens in practice.

    An extractor reading a real page returns null for anything the page does
    not state. A schema that declares those fields as plain strings therefore
    throws away every record on the page over one absent value -- and the raw
    message ("None is not of type 'string'") names neither the field nor the
    fix. Only the null case gets a hint; guessing at the others would be worse
    than the plain message.
    """
    if exc.validator != "type" or exc.instance is not None:
        return ""
    declared = exc.validator_value
    if isinstance(declared, str):
        allowed = f'["{declared}", "null"]'
    elif isinstance(declared, list) and "null" not in declared:
        allowed = json.dumps([*declared, "null"])
    else:
        return ""
    field = exc.json_path.rsplit(".", 1)[-1]
    return (
        f" The page did not state a value for {field}. If that is expected, "
        f'declare it as {{"type": {allowed}}} so a missing value does not '
        "discard every record on the page."
    )


def validated_extraction_rows(
    contract: ExtractionContract,
    payload_json: Any,
    *,
    url: str,
    fetched_at: str,
) -> list[dict[str, Any]]:
    """Validate one extraction payload and attach deterministic provenance."""
    try:
        jsonschema.validate(instance=payload_json, schema=contract.schema)
    except jsonschema.ValidationError as exc:
        raise FirecrawlConfigError(
            f"Firecrawl structured output for {url} violated the extraction "
            f"schema at {exc.json_path}: {exc.message}.{_schema_repair_hint(exc)}"
        ) from exc
    if not isinstance(payload_json, dict):
        raise FirecrawlConfigError(f"Firecrawl structured output for {url} must be a JSON object.")
    records = payload_json.get(contract.records_field)
    if not isinstance(records, list):
        raise FirecrawlConfigError(
            f"Firecrawl structured output for {url} must contain a records array."
        )
    if len(records) > _MAX_RECORDS_PER_PAGE:
        raise FirecrawlConfigError(
            f"Firecrawl returned {len(records):,} records for one page; "
            f"the safety limit is {_MAX_RECORDS_PER_PAGE:,}."
        )
    rows: list[dict[str, Any]] = []
    for index, record in enumerate(records):
        row = {column: record.get(column) for column in contract.columns}
        row.update(
            {
                "lodge_source_url": url,
                "lodge_retrieved_at": fetched_at,
                "lodge_record_index": index,
                "lodge_extraction_status": "ok",
                "lodge_extraction_error": None,
            }
        )
        rows.append(row)
    return rows


def extraction_error_row(
    contract: ExtractionContract,
    *,
    url: str,
    fetched_at: str,
    error: str,
) -> dict[str, Any]:
    row: dict[str, Any] = {column: None for column in contract.columns}
    row.update(
        {
            "lodge_source_url": url,
            "lodge_retrieved_at": fetched_at,
            "lodge_record_index": -1,
            "lodge_extraction_status": "error",
            "lodge_extraction_error": _safe_error(error),
        }
    )
    return row


def _parse_schema(raw_schema: Any) -> dict[str, Any]:
    if isinstance(raw_schema, dict):
        encoded = json.dumps(raw_schema, separators=(",", ":"))
        schema = raw_schema
    elif isinstance(raw_schema, str) and raw_schema.strip():
        encoded = raw_schema
        try:
            schema = json.loads(raw_schema)
        except ValueError as exc:
            raise FirecrawlConfigError("config.extraction_schema must contain valid JSON.") from exc
    else:
        raise FirecrawlConfigError("config.extraction_schema is required for extract.")
    if len(encoded.encode("utf-8")) > _MAX_SCHEMA_BYTES:
        raise FirecrawlConfigError(
            f"config.extraction_schema must be {_MAX_SCHEMA_BYTES:,} bytes or fewer."
        )
    if not isinstance(schema, dict):
        raise FirecrawlConfigError("config.extraction_schema must contain a JSON object.")
    return schema


def _is_scalar_column(definition: dict[str, Any]) -> bool:
    if "enum" in definition:
        enum = definition["enum"]
        return (
            isinstance(enum, list)
            and bool(enum)
            and all(value is None or isinstance(value, (str, int, float, bool)) for value in enum)
        )
    kind = definition.get("type")
    kinds = {kind} if isinstance(kind, str) else set(kind) if isinstance(kind, list) else set()
    return bool(kinds) and kinds.issubset(_SCALAR_TYPES)


def _contains_schema_reference(value: Any) -> bool:
    if isinstance(value, dict):
        if "$ref" in value or "$dynamicRef" in value:
            return True
        return any(_contains_schema_reference(item) for item in value.values())
    if isinstance(value, list):
        return any(_contains_schema_reference(item) for item in value)
    return False


__all__ = [
    "ExtractionContract",
    "coerce_extraction_key_columns",
    "coerce_extraction_prompt",
    "extract_one",
    "refuse_platform_extraction",
    "parse_extraction_contract",
    "validated_extraction_rows",
]
