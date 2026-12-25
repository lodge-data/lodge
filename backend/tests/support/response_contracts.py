"""Check live API responses against their documented response models.

Routes documented with ``backend.api.response_docs`` serve the handler's dict
unchanged, so nothing at runtime notices when a renderer gains a key the
model does not declare -- generated clients would then hide it in
``additional_properties`` and coding agents would never see it. The test
client runs every 2xx JSON response from a route whose response model is an
``OpenResponse`` (directly, or through ``documented``) through
:func:`check_documented_response`, which validates the payload against the
model and fails on any key the model does not declare, at any depth.

Set ``LODGE_RESPONSE_CAPTURE_DIR`` to also write each checked payload there,
one JSON file per response, for parsing through the generated SDKs.
"""

from __future__ import annotations

import json
import os
import typing
import uuid
from pathlib import Path
from typing import Any

from fastapi.routing import APIRoute
from pydantic import BaseModel, TypeAdapter, ValidationError
from starlette.routing import Match

from backend.api.response_docs import OpenResponse, documented_type

# Models whose payloads carry keys by design: per-action results and
# function-authored manifests. Their declared keys are still type-checked.
OPEN_BY_DESIGN = frozenset(
    {"SpreadsheetActionApplied", "FunctionDryRunManifest", "FunctionDryRunOutput"}
)

_ROUTE_CACHE: dict[tuple[int, str, str], tuple[APIRoute | None, Any]] = {}


def _documented_type(route: APIRoute) -> Any:
    response_model = route.response_model
    documented = documented_type(response_model)
    if documented is not None:
        return documented
    inner = typing.get_args(response_model)
    candidate = inner[0] if typing.get_origin(response_model) is list and inner else response_model
    if isinstance(candidate, type) and issubclass(candidate, OpenResponse):
        return response_model
    return None


def _route_for(app: Any, method: str, path: str) -> tuple[APIRoute | None, Any]:
    key = (id(app), method, path)
    if key not in _ROUTE_CACHE:
        found: tuple[APIRoute | None, Any] = (None, None)
        scope = {"type": "http", "path": path, "method": method}
        for route in app.routes:
            if isinstance(route, APIRoute) and route.matches(scope)[0] == Match.FULL:
                found = (route, _documented_type(route))
                break
        _ROUTE_CACHE[key] = found
    return _ROUTE_CACHE[key]


def undeclared_keys(value: Any, where: str = "$") -> list[str]:
    """Paths of keys present in the payload but not declared by its model."""

    found: list[str] = []
    if isinstance(value, BaseModel):
        if type(value).__name__ not in OPEN_BY_DESIGN:
            found.extend(f"{where}.{key}" for key in value.model_extra or {})
        for name in type(value).model_fields:
            found.extend(undeclared_keys(getattr(value, name), f"{where}.{name}"))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            found.extend(undeclared_keys(item, f"{where}[{index}]"))
    elif isinstance(value, dict):
        for key, item in value.items():
            found.extend(undeclared_keys(item, f"{where}.{key}"))
    return found


def check_documented_response(documented_type: Any, payload: Any, *, label: str) -> None:
    try:
        parsed = TypeAdapter(documented_type).validate_python(payload)
    except ValidationError as exc:
        raise AssertionError(f"{label}: response does not match its documented model\n{exc}")
    extra = undeclared_keys(parsed)
    assert not extra, (
        f"{label}: response carries keys its documented model does not declare, so "
        f"generated clients cannot see them: {extra[:20]}"
    )


def _capture(route: APIRoute, method: str, status: int, payload: Any) -> None:
    directory = os.environ.get("LODGE_RESPONSE_CAPTURE_DIR")
    if not directory:
        return
    target = Path(directory)
    target.mkdir(parents=True, exist_ok=True)
    record = {"path": route.path, "method": method, "status": status, "payload": payload}
    (target / f"{uuid.uuid4().hex}.json").write_text(json.dumps(record))


def install_response_contract_check(client: Any) -> None:
    """Wrap ``client.request`` so documented responses are checked as tests run."""

    original = client.request

    def request(method: str, url: Any, *args: Any, **kwargs: Any) -> Any:
        response = original(method, url, *args, **kwargs)
        if not 200 <= response.status_code < 300:
            return response
        if "application/json" not in response.headers.get("content-type", ""):
            return response
        route, documented_type = _route_for(client.app, method.upper(), response.request.url.path)
        if route is None or documented_type is None:
            return response
        payload = response.json()
        check_documented_response(documented_type, payload, label=f"{method.upper()} {route.path}")
        _capture(route, method.upper(), response.status_code, payload)
        return response

    client.request = request


__all__ = [
    "OPEN_BY_DESIGN",
    "check_documented_response",
    "install_response_contract_check",
    "undeclared_keys",
]
