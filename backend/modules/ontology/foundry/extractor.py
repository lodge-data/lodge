"""Run entity-record extraction through any chat-completions-shaped client.

Works with every provider Lodge's LLM layer can construct — OpenAI-style
endpoints, vLLM-served in-house models, and the ChatGPT Codex transport —
because all of them expose ``client.chat.completions.create``. Providers
that support JSON-schema response formats get the schema; others rely on
the prompt's JSON-only instruction, and validation fails closed either
way with a categorical ``failed`` extraction.
"""

from __future__ import annotations

import logging
import time
from typing import Any

from backend.modules.ontology.foundry.records import (
    ENTITY_RECORD_PROMPT_VERSION,
    DocumentExtraction,
    ExtractionOutputTruncatedError,
    entity_record_response_schema,
    entity_record_system_prompt,
    format_extraction_user_message,
    parse_extraction_response,
)

logger = logging.getLogger(__name__)

DEFAULT_MAX_DOCUMENT_CHARS = 60_000


def extract_document(
    client: Any,
    *,
    model: str,
    document_id: str,
    text: str,
    provider: str,
    use_response_schema: bool = False,
    max_document_chars: int = DEFAULT_MAX_DOCUMENT_CHARS,
    source_header: str = "",
    roster_record_ids: frozenset[str] = frozenset(),
    type_scope: dict[str, list[dict[str, Any]]] | None = None,
) -> DocumentExtraction:
    """Extract consolidated entity records from one document.

    ``source_header`` carries source identity lines (title, URL) that anchor
    extraction: they disambiguate same-name entities across sources and give
    the model salient-context cues the body text may not repeat."""

    extractor = {
        "provider": provider,
        "model": model,
        "prompt_version": ENTITY_RECORD_PROMPT_VERSION + (".scoped-v1" if type_scope else ""),
    }
    if len(text) > max_document_chars:
        return DocumentExtraction(
            document_id=document_id,
            extraction_state="failed",
            extractor={
                **extractor,
                "failure_kind": "input_exceeds_call_limit",
            },
            notes=(
                f"input has {len(text)} characters, exceeding the per-call "
                f"limit of {max_document_chars}; caller must chunk without truncation"
            ),
        )
    body = text
    request: dict[str, Any] = {
        "model": model,
        "messages": [
            {"role": "system", "content": entity_record_system_prompt(type_scope=type_scope)},
            {
                "role": "user",
                "content": format_extraction_user_message(
                    document_id,
                    body,
                    source_header=source_header,
                    truncated=False,
                ),
            },
        ],
    }
    if use_response_schema:
        request["response_format"] = {
            "type": "json_schema",
            "json_schema": {
                "name": "document_extraction",
                "schema": entity_record_response_schema(type_scope=type_scope),
            },
        }
    started = time.perf_counter()
    raw = ""
    response: Any = None
    try:
        response = client.chat.completions.create(**request)
        _record_token_usage(provider=provider, model=model, response=response)
        choices = getattr(response, "choices", None) or []
        finish_reason = getattr(choices[0], "finish_reason", None) if choices else None
        if finish_reason in {"length", "max_tokens", "max_output_tokens"}:
            raise ExtractionOutputTruncatedError(
                f"provider stopped extraction at output limit ({finish_reason})"
            )
        raw = response.choices[0].message.content or ""
        extraction = parse_extraction_response(
            raw,
            document_id=document_id,
            extractor=extractor,
            roster_record_ids=roster_record_ids,
        )
    except Exception as exc:  # categorical failure; caller decides retries
        failure_kind = (
            "output_truncated"
            if isinstance(exc, ExtractionOutputTruncatedError)
            else "provider_or_parse_failure"
        )
        extraction = DocumentExtraction(
            document_id=document_id,
            extraction_state="failed",
            extractor={**extractor, "failure_kind": failure_kind},
            notes=f"{type(exc).__name__}: {exc}"[:500],
        )
        extraction.teacher_traces = [
            _teacher_trace(
                document_id=document_id,
                provider=provider,
                model=model,
                prompt_version=extractor["prompt_version"],
                request=request,
                raw_response=raw,
                response=response,
                parsed_response=None,
                error=f"{type(exc).__name__}: {exc}",
            )
        ]
        extraction.extractor["duration_sec"] = f"{time.perf_counter() - started:.2f}"
        return extraction
    extraction.teacher_traces = [
        _teacher_trace(
            document_id=document_id,
            provider=provider,
            model=model,
            prompt_version=extractor["prompt_version"],
            request=request,
            raw_response=raw,
            response=response,
            parsed_response=extraction.model_dump(mode="json", exclude={"teacher_traces"}),
            error=None,
        )
    ]
    extraction.extractor["duration_sec"] = f"{time.perf_counter() - started:.2f}"
    return extraction


def _json_safe(value: Any) -> Any:
    """Recursively coerce a provider object into JSON-serializable primitives.

    Provider SDKs return pydantic models, plain objects, or ``SimpleNamespace``
    depending on transport, and they nest. Anything not representable falls
    back to ``str`` rather than raising, because a teacher trace must never be
    the reason an otherwise successful extraction is lost.
    """

    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    dump = getattr(value, "model_dump", None)
    if callable(dump):
        try:
            return dump(mode="json")
        except Exception:  # noqa: BLE001 - fall through to structural coercion
            pass
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_json_safe(item) for item in value]
    if hasattr(value, "__dict__"):
        return {str(key): _json_safe(item) for key, item in vars(value).items()}
    return str(value)


def _record_token_usage(*, provider: str, model: str, response: Any) -> None:
    """Bill extraction token spend to the tenant's usage ledger.

    Extraction is the largest LLM consumer in Lodge, so without this the
    per-tenant budget breaker in the extraction batch runner reads an empty
    ``TokenUsage`` table and can never trip. Recorded as soon as the provider
    responds, because the tokens are spent whether or not parsing succeeds.
    """

    usage = getattr(response, "usage", None)
    if usage is None:
        return
    from backend.core.ops.token_usage import record_usage_background
    from backend.core.ops.usage_introspection import extract_usage_details

    try:
        details = extract_usage_details(usage)
        record_usage_background(
            provider=provider,
            model_id=model,
            input_tokens=details.prompt_tokens,
            output_tokens=details.completion_tokens,
            cached_input_tokens=details.cached_tokens,
            already_accounted=details.accounted,
        )
    except Exception:
        # Never fail an extraction over accounting, but never lose it silently
        # either: an unrecorded call is spend the budget breaker cannot see.
        logger.exception(
            "extraction token usage not recorded provider=%s model=%s", provider, model
        )


def _teacher_trace(
    *,
    document_id: str,
    provider: str,
    model: str,
    prompt_version: str,
    request: dict[str, Any],
    raw_response: str,
    response: Any,
    parsed_response: dict[str, Any] | None,
    error: str | None,
) -> dict[str, Any]:
    """Return the complete, JSON-safe teacher interaction without previews."""

    # NOTE: coercion must be recursive. ``vars()`` is shallow, and provider
    # usage objects nest (OpenAI and the Codex transport both put
    # prompt_tokens_details / completion_tokens_details one level down), so a
    # shallow copy leaves unserializable objects inside a dict this function
    # promises is JSON-safe. The trace lands in DocumentExtraction.teacher_traces,
    # so anything left unconverted crashes every caller that dumps the model.

    usage = _json_safe(getattr(response, "usage", None))
    choice = None
    choices = getattr(response, "choices", None) or []
    if choices:
        choice = choices[0]
    return {
        "schema_version": 1,
        "document_id": document_id,
        "provider": provider,
        "model": model,
        "prompt_version": prompt_version,
        "request": request,
        "raw_response": raw_response,
        "parsed_response": parsed_response,
        "response_metadata": {
            "id": getattr(response, "id", None),
            "model": getattr(response, "model", None),
            "created": getattr(response, "created", None),
            "finish_reason": getattr(choice, "finish_reason", None),
            "usage": usage,
        },
        "error": error,
    }


__all__ = [
    "DEFAULT_MAX_DOCUMENT_CHARS",
    "extract_document",
]
