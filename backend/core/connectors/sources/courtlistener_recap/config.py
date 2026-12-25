"""Configuration and request helpers for the CourtListener RECAP connector."""

from __future__ import annotations

from typing import Any, Optional
from urllib.parse import urlparse

from backend.core.connectors.sources.config_coerce import coerce_int

_BASE_URL = "https://www.courtlistener.com/api/rest/v4"
_DEFAULT_USER_AGENT = "Mozilla/5.0 (compatible; LodgeCourtListenerBot/1.0; +https://joinlodge.com)"
_DEFAULT_TIMEOUT_SECONDS = 30
_MIN_TIMEOUT_SECONDS = 5
_MAX_TIMEOUT_SECONDS = 120
_DEFAULT_RETRY_MAX_ATTEMPTS = 5
_MIN_RETRY_MAX_ATTEMPTS = 1
_MAX_RETRY_MAX_ATTEMPTS = 10
_DEFAULT_RETRY_BASE_DELAY_SECONDS = 2
_MIN_RETRY_BASE_DELAY_SECONDS = 1
_MAX_RETRY_BASE_DELAY_SECONDS = 60
_DEFAULT_RETRY_MAX_DELAY_SECONDS = 60
_MIN_RETRY_MAX_DELAY_SECONDS = 1
_MAX_RETRY_MAX_DELAY_SECONDS = 300
_DEFAULT_MAX_RECORDS = 100
_MIN_MAX_RECORDS = 1
_MAX_MAX_RECORDS = 5000
_DEFAULT_PAGE_SIZE = 100
_MIN_PAGE_SIZE = 1
_MAX_PAGE_SIZE = 100
_ADVANCED_FILTER_SLOTS = 5
_MAX_FILTER_KEY_LENGTH = 128
_MAX_FILTER_VALUE_LENGTH = 2048
_COURTLISTENER_HOST = "www.courtlistener.com"
_RESERVED_QUERY_PARAMS = {"page", "cursor", "page_size"}

_RESOURCE_ENDPOINTS: dict[str, str] = {
    "recap_documents": "recap-documents",
    "docket_entries": "docket-entries",
    "dockets": "dockets",
    "parties": "parties",
    "attorneys": "attorneys",
}

_RESOURCE_FILTERS: dict[str, dict[str, str]] = {
    "court_id": {
        "recap_documents": "docket_entry__docket__court",
        "docket_entries": "docket__court",
        "dockets": "court",
        "parties": "docket__court",
        "attorneys": "docket__court",
    },
    "docket_id": {
        "recap_documents": "docket_entry__docket",
        "docket_entries": "docket",
        "dockets": "id",
        "parties": "docket",
        "attorneys": "docket",
    },
    "docket_number": {
        "recap_documents": "docket_entry__docket__docket_number",
        "docket_entries": "docket__docket_number",
        "dockets": "docket_number",
        "parties": "docket__docket_number",
        "attorneys": "docket__docket_number",
    },
    "case_name": {
        "recap_documents": "docket_entry__docket__case_name__icontains",
        "docket_entries": "docket__case_name__icontains",
        "dockets": "case_name__icontains",
        "parties": "docket__case_name__icontains",
        "attorneys": "docket__case_name__icontains",
    },
}

_DIRECT_FILTERS: dict[str, str] = {
    "docket_entry_id": "docket_entry",
    "recap_document_id": "id",
    "pacer_doc_id": "pacer_doc_id",
    "document_number": "document_number",
    "attachment_number": "attachment_number",
    "date_modified_on_or_after": "date_modified__gte",
    "date_modified_on_or_before": "date_modified__lte",
    "date_filed_on_or_after": "date_filed__gte",
    "date_filed_on_or_before": "date_filed__lte",
}


class CourtListenerRECAPConfigError(ValueError):
    """Operator-supplied config is missing required fields or has a bad shape."""


def _stringify(value: Any) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, str):
        stripped = value.strip()
        return stripped or None
    return str(value)


def _normalize_filter_key(value: Any, *, field: str) -> Optional[str]:
    key = _stringify(value)
    if key is None:
        return None
    if len(key) > _MAX_FILTER_KEY_LENGTH:
        raise CourtListenerRECAPConfigError(
            f"config.{field} must be {_MAX_FILTER_KEY_LENGTH} characters or fewer."
        )
    if key in _RESERVED_QUERY_PARAMS:
        raise CourtListenerRECAPConfigError(
            f"config.{field} may not set pagination parameter {key!r}."
        )
    return key


def _normalize_filter_value(value: Any, *, field: str) -> Optional[str]:
    normalized = _stringify(value)
    if normalized is None:
        return None
    if len(normalized) > _MAX_FILTER_VALUE_LENGTH:
        raise CourtListenerRECAPConfigError(
            f"config.{field} must be {_MAX_FILTER_VALUE_LENGTH} characters or fewer."
        )
    return normalized


def _add_string_filter(
    params: dict[str, Any],
    *,
    config: dict[str, Any],
    config_key: str,
    api_key: str,
) -> None:
    value = _normalize_filter_value(config.get(config_key), field=config_key)
    if value is not None:
        params[api_key] = value


def _add_int_filter(
    params: dict[str, Any],
    *,
    config: dict[str, Any],
    config_key: str,
    api_key: str,
) -> None:
    value = config.get(config_key)
    if value is None or value == "":
        return
    if isinstance(value, bool):
        raise CourtListenerRECAPConfigError(f"config.{config_key} must be an integer.")
    if isinstance(value, int):
        params[api_key] = value
        return
    if isinstance(value, str) and value.strip().isdigit():
        params[api_key] = int(value.strip())
        return
    raise CourtListenerRECAPConfigError(f"config.{config_key} must be an integer.")


def _add_id_list_filter(params: dict[str, Any], value: Any, api_key: str, field: str) -> None:
    if value is None:
        return
    if isinstance(value, str):
        items = [item.strip() for item in value.split(",")]
    elif isinstance(value, list):
        items = []
        for item in value:
            item_value = _stringify(item)
            if item_value is not None:
                if len(item_value) > _MAX_FILTER_VALUE_LENGTH:
                    raise CourtListenerRECAPConfigError(
                        f"config.{field} entries must be "
                        f"{_MAX_FILTER_VALUE_LENGTH} characters or fewer."
                    )
                items.extend(part.strip() for part in item_value.split(","))
    else:
        raise CourtListenerRECAPConfigError(f"config.{field} must be a list of IDs.")
    normalized = [item for item in items if item]
    if any(len(item) > _MAX_FILTER_VALUE_LENGTH for item in normalized):
        raise CourtListenerRECAPConfigError(
            f"config.{field} entries must be {_MAX_FILTER_VALUE_LENGTH} characters or fewer."
        )
    if normalized:
        params[api_key] = ",".join(normalized)


def _add_resource_filter(
    params: dict[str, Any],
    *,
    config: dict[str, Any],
    resource: str,
    config_key: str,
    integer: bool = False,
) -> None:
    api_key = _RESOURCE_FILTERS[config_key][resource]
    if integer:
        _add_int_filter(params, config=config, config_key=config_key, api_key=api_key)
    else:
        _add_string_filter(params, config=config, config_key=config_key, api_key=api_key)


def _normalize_advanced_filters(value: Any) -> dict[str, str]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise CourtListenerRECAPConfigError("config.advanced_filters must be an object.")

    normalized: dict[str, str] = {}
    for index in range(1, _ADVANCED_FILTER_SLOTS + 1):
        name_key = f"filter_{index}_name"
        value_key = f"filter_{index}_value"
        filter_name = _normalize_filter_key(
            value.get(name_key),
            field=f"advanced_filters.{name_key}",
        )
        filter_value = _normalize_filter_value(
            value.get(value_key),
            field=f"advanced_filters.{value_key}",
        )
        if filter_name is None and filter_value is None:
            continue
        if filter_name is None or filter_value is None:
            raise CourtListenerRECAPConfigError(
                f"config.advanced_filters slot {index} must include both name and value."
            )
        normalized[filter_name] = filter_value
    return normalized


def _build_query_params(config: dict[str, Any], resource: str) -> dict[str, Any]:
    params: dict[str, Any] = {}

    _add_resource_filter(params, config=config, resource=resource, config_key="court_id")
    _add_resource_filter(
        params,
        config=config,
        resource=resource,
        config_key="docket_id",
        integer=True,
    )
    _add_resource_filter(params, config=config, resource=resource, config_key="docket_number")
    _add_resource_filter(params, config=config, resource=resource, config_key="case_name")

    for config_key, api_key in _DIRECT_FILTERS.items():
        if config_key in {
            "docket_entry_id",
            "recap_document_id",
            "document_number",
            "attachment_number",
        }:
            _add_int_filter(params, config=config, config_key=config_key, api_key=api_key)
        else:
            _add_string_filter(params, config=config, config_key=config_key, api_key=api_key)
    _add_id_list_filter(
        params,
        config.get("pacer_doc_ids"),
        "pacer_doc_id__in",
        "pacer_doc_ids",
    )
    params.update(_normalize_advanced_filters(config.get("advanced_filters")))
    return params


def _normalize_config(config: dict[str, Any]) -> dict[str, Any]:
    resource = str(config.get("resource") or "recap_documents").strip()
    if resource not in _RESOURCE_ENDPOINTS:
        raise CourtListenerRECAPConfigError(
            f"config.resource must be one of {sorted(_RESOURCE_ENDPOINTS)}."
        )

    query_params = _build_query_params(config, resource)
    max_records = coerce_int(
        config.get("max_records_per_sync"),
        field="max_records_per_sync",
        default=_DEFAULT_MAX_RECORDS,
        minimum=_MIN_MAX_RECORDS,
        maximum=_MAX_MAX_RECORDS,
        error_class=CourtListenerRECAPConfigError,
    )
    page_size = coerce_int(
        config.get("page_size"),
        field="page_size",
        default=_DEFAULT_PAGE_SIZE,
        minimum=_MIN_PAGE_SIZE,
        maximum=_MAX_PAGE_SIZE,
        error_class=CourtListenerRECAPConfigError,
    )
    timeout_seconds = coerce_int(
        config.get("request_timeout_seconds"),
        field="request_timeout_seconds",
        default=_DEFAULT_TIMEOUT_SECONDS,
        minimum=_MIN_TIMEOUT_SECONDS,
        maximum=_MAX_TIMEOUT_SECONDS,
        error_class=CourtListenerRECAPConfigError,
    )
    retry_max_attempts = coerce_int(
        config.get("request_retry_max_attempts"),
        field="request_retry_max_attempts",
        default=_DEFAULT_RETRY_MAX_ATTEMPTS,
        minimum=_MIN_RETRY_MAX_ATTEMPTS,
        maximum=_MAX_RETRY_MAX_ATTEMPTS,
        error_class=CourtListenerRECAPConfigError,
    )
    retry_base_delay_seconds = coerce_int(
        config.get("request_retry_base_delay_seconds"),
        field="request_retry_base_delay_seconds",
        default=_DEFAULT_RETRY_BASE_DELAY_SECONDS,
        minimum=_MIN_RETRY_BASE_DELAY_SECONDS,
        maximum=_MAX_RETRY_BASE_DELAY_SECONDS,
        error_class=CourtListenerRECAPConfigError,
    )
    retry_max_delay_seconds = coerce_int(
        config.get("request_retry_max_delay_seconds"),
        field="request_retry_max_delay_seconds",
        default=_DEFAULT_RETRY_MAX_DELAY_SECONDS,
        minimum=_MIN_RETRY_MAX_DELAY_SECONDS,
        maximum=_MAX_RETRY_MAX_DELAY_SECONDS,
        error_class=CourtListenerRECAPConfigError,
    )
    if retry_base_delay_seconds > retry_max_delay_seconds:
        raise CourtListenerRECAPConfigError(
            "config.request_retry_base_delay_seconds must be less than or equal to "
            "config.request_retry_max_delay_seconds."
        )
    user_agent = str(config.get("user_agent") or _DEFAULT_USER_AGENT).strip()
    if not user_agent:
        user_agent = _DEFAULT_USER_AGENT
    if len(user_agent) > 512:
        raise CourtListenerRECAPConfigError("config.user_agent must be 512 characters or fewer.")

    include_plain_text = config.get("include_plain_text")
    if include_plain_text is None:
        include_plain_text = True
    if not isinstance(include_plain_text, bool):
        raise CourtListenerRECAPConfigError("config.include_plain_text must be boolean.")
    require_plain_text = config.get("require_plain_text")
    if require_plain_text is None:
        require_plain_text = False
    if not isinstance(require_plain_text, bool):
        raise CourtListenerRECAPConfigError("config.require_plain_text must be boolean.")

    return {
        "resource": resource,
        "query_params": query_params,
        "max_records_per_sync": max_records,
        "page_size": page_size,
        "request_timeout_seconds": timeout_seconds,
        "request_retry_max_attempts": retry_max_attempts,
        "request_retry_base_delay_seconds": retry_base_delay_seconds,
        "request_retry_max_delay_seconds": retry_max_delay_seconds,
        "user_agent": user_agent,
        "include_plain_text": include_plain_text,
        "require_plain_text": require_plain_text,
    }


def _normalize_credentials(credentials: dict[str, Any]) -> dict[str, str]:
    token = credentials.get("api_token")
    if not isinstance(token, str) or not token.strip():
        raise CourtListenerRECAPConfigError("credentials.api_token is required.")
    return {"api_token": token.strip()}


def _api_url_for_resource(resource: str) -> str:
    return f"{_BASE_URL}/{_RESOURCE_ENDPOINTS[resource]}/"


def _validate_next_url(value: Any) -> Optional[str]:
    if not isinstance(value, str) or not value:
        return None
    parsed = urlparse(value)
    if parsed.scheme != "https" or parsed.netloc != _COURTLISTENER_HOST:
        raise CourtListenerRECAPConfigError("CourtListener API returned an unsafe pagination URL.")
    if not parsed.path.startswith("/api/rest/v4/"):
        raise CourtListenerRECAPConfigError(
            "CourtListener API returned an unexpected pagination URL."
        )
    return value


def _headers(config: dict[str, Any], credentials: dict[str, str]) -> dict[str, str]:
    return {
        "Accept": "application/json",
        "User-Agent": str(config["user_agent"]),
        "Authorization": f"Token {credentials['api_token']}",
    }


def _params(config: dict[str, Any]) -> dict[str, Any]:
    params = dict(config["query_params"])
    params.setdefault("page_size", config["page_size"])
    return params
