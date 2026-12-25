"""The packed network graph read, the Python twin of the TypeScript
``network`` module.

This is the one surface whose result is bytes rather than JSON, and the one
that can legitimately answer "not yet": the projection behind it is built
asynchronously, so a caller asking for a graph still being assembled gets
``{"status": "preparing"}`` and is expected to ask again.
"""

from __future__ import annotations

import json
import uuid as _uuid_module
from typing import Any, Literal, Mapping, Optional

from lodge_sdk.client import LodgeClient

GraphSpace = Literal["projection", "lnglat"]

_BOUNDS_KEYS = ("min_x", "min_y", "max_x", "max_y")


class NetworkRequestError(ValueError):
    """An option failed validation before any request was sent."""


def _integer(value: Any, name: str, fallback: int, minimum: int, maximum: int) -> int:
    if value is None:
        return fallback
    if not isinstance(value, int) or isinstance(value, bool):
        raise NetworkRequestError(f"{name} must be an integer.")
    if value < minimum or value > maximum:
        raise NetworkRequestError(f"{name} must be between {minimum} and {maximum}.")
    return value


def _boolean(value: Any, name: str) -> Optional[bool]:
    if value is None:
        return None
    if not isinstance(value, bool):
        raise NetworkRequestError(f"{name} must be a boolean.")
    return value


def _bounds(value: Mapping[str, Any]) -> dict[str, float]:
    unknown = set(value) - set(_BOUNDS_KEYS)
    if unknown:
        raise NetworkRequestError(f"Unknown bounds key: {sorted(unknown)[0]}")
    numbers: dict[str, float] = {}
    for key in _BOUNDS_KEYS:
        item = value.get(key)
        if not isinstance(item, (int, float)) or isinstance(item, bool):
            raise NetworkRequestError(f"bounds.{key} must be a finite number.")
        numbers[key] = float(item)
    return numbers


class NetworkReads:
    """The packed network graph, scoped to one project."""

    def __init__(self, client: LodgeClient, project_id: str | _uuid_module.UUID) -> None:
        if not project_id:
            raise NetworkRequestError("project_id is required.")
        self._client = client
        self._project_id = str(project_id)

    def get_network_graph(
        self,
        *,
        include_labels: Optional[bool] = None,
        overview: Optional[bool] = None,
        ids_only: Optional[bool] = None,
        max_nodes: Optional[int] = None,
        max_edges: Optional[int] = None,
        space: GraphSpace = "projection",
        bounds: Optional[Mapping[str, Any]] = None,
        color_property: Optional[str] = None,
    ) -> dict[str, Any]:
        if space not in ("projection", "lnglat"):
            raise NetworkRequestError("space must be projection or lnglat.")
        if space != "lnglat" and bounds is not None:
            raise NetworkRequestError("bounds is only valid when space is lnglat.")
        if color_property is not None and not isinstance(color_property, str):
            raise NetworkRequestError("color_property must be a string.")

        params: dict[str, Any] = {
            "project_id": self._project_id,
            "include_labels": _boolean(include_labels, "include_labels"),
            "overview": _boolean(overview, "overview"),
            "ids_only": _boolean(ids_only, "ids_only"),
            "max_nodes": _integer(max_nodes, "max_nodes", 25_000, 1, 50_000),
            "max_edges": _integer(max_edges, "max_edges", 50_000, 1, 100_000),
            "space": space,
            "color_property": color_property,
        }
        if space == "lnglat" and bounds is not None:
            params.update(_bounds(bounds))

        response = self._client.request_binary("/api/network/graph/binary", params=params)

        if response.status == 202:
            # The body is a JSON detail describing build progress. A projection
            # mid-write can answer 202 with a non-JSON body, so a parse failure
            # degrades to "no detail" rather than to an error: the caller's
            # correct action is the same either way, which is to retry.
            try:
                detail: Any = json.loads(response.content.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                detail = None
            return {"status": "preparing", "detail": detail}

        return {
            "status": "ready",
            "content": response.content,
            "projection_status": response.headers.get(
                "x-lodge-network-graph-projection-status"
            ),
            "current_signature": response.headers.get(
                "x-lodge-network-graph-current-signature"
            ),
            "etag": response.headers.get("etag"),
        }
