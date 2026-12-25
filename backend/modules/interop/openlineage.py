"""OpenLineage event emission.

OpenLineage is a vendor-neutral spec for tracking data lineage
across systems (https://openlineage.io/). It defines a JSON-LD
event shape that triple stores like Marquez, DataHub, and
DataHub-Spark-listener consume natively. By emitting OpenLineage
RunEvents from Lodge, institutional deployments can plug an
existing collector at the boundary and get cross-system lineage
visibility with no custom integration code.

This module is the **adapter at the boundary**. Internal
representation stays in `asset_materialization` rows + asset
edges; the OpenLineage shape is built on demand from those
primitives. Adopting the standard at the export boundary (not
the internal data model) keeps the internal representation
flexible while still letting a Marquez deployment consume
Lodge lineage with no custom code on the receiving side.

Spec compliance:
  - Schema URL pinned to v1.0.5 (the version targeted by
    Marquez 0.40+, DataHub 0.13+, and the OpenLineage Python
    client 1.x). Operators on older collectors can override
    via the producer URL if needed.
  - ``run.runId`` is a UUID per spec.
  - ``job.namespace`` carries the per-tenant namespace from
    settings — admins can run multiple Lodge instances
    against one shared collector and disambiguate by namespace.
  - ``inputs[]`` and ``outputs[]`` carry one dataset entry each
    per linked asset; the dataset ``namespace`` follows the
    same per-tenant convention.

Disabled mode: ``OpenLineageEmitter.emit`` short-circuits when
``settings.openlineage_enabled`` is False (or the endpoint is
empty). The admin preview endpoint always returns the JSON
regardless of the flag — operators want to inspect what WOULD
be sent before they enable.

Fail-open: every dispatch path logs at WARNING and returns
without raising. OpenLineage emission is auxiliary — a
collector outage must never block the underlying materialization.
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from typing import Any, Optional, Protocol

from backend.config import settings as default_settings

logger = logging.getLogger(__name__)


# OpenLineage spec — pinned to a known-good version. Bumping
# this means re-validating against Marquez + DataHub.
SCHEMA_URL = "https://openlineage.io/spec/1-0-5/OpenLineage.json"

# RunEvent state machine values per spec.
EVENT_TYPE_START = "START"
EVENT_TYPE_COMPLETE = "COMPLETE"
EVENT_TYPE_ABORT = "ABORT"
EVENT_TYPE_FAIL = "FAIL"
EVENT_TYPES = frozenset({EVENT_TYPE_START, EVENT_TYPE_COMPLETE, EVENT_TYPE_ABORT, EVENT_TYPE_FAIL})


class InvalidEventTypeError(ValueError):
    """Raised when ``event_type`` isn't one of :data:`EVENT_TYPES`."""


class HttpPoster(Protocol):
    """Delivery abstraction matching the existing alert / webhook /
    Slack pattern. Tests pass a fake that captures calls; the
    real impl uses httpx. Implementations MUST NOT raise —
    transport errors land in the return tuple so the caller can
    log at WARNING + move on."""

    def post(
        self,
        url: str,
        *,
        json_body: dict[str, Any],
        headers: dict[str, str],
        timeout: float,
    ) -> tuple[Optional[int], Optional[str]]:
        """Return ``(status_code, error_message)``.

        Contract:
          - On a TRANSPORT failure (DNS, TCP, TLS, timeout):
            return ``(None, "<short cause>")``. The collector
            never received the request.
          - On a server response — including non-2xx like 400 or
            500 — return ``(<int>, None)``. ``error_message``
            MUST stay ``None`` because the emitter logs the
            non-2xx via the ``status_code`` branch and would
            otherwise log the same dispatch twice with
            different messages.

        Implementations MUST NOT raise — both branches above are
        return-only. A buggy poster that raises is contained at
        the emitter boundary (try/except + WARNING log), but the
        protocol contract forbids it.
        """
        ...


def job_namespace(tenant_id: Optional[uuid.UUID], *, base: str) -> str:
    """Per-tenant OpenLineage namespace string.

    A shared collector ingesting from multiple Lodge instances
    needs each instance's events under a stable, distinct
    namespace. Per-tenant suffixing makes one Lodge deployment
    safe to fan into a shared Marquez even when the operator runs
    multiple tenants on one cluster.

    NULL-tenant rows use ``<base>.platform`` so they're disjoint
    from any UUID-suffixed real tenant.
    """
    if tenant_id is None:
        return f"{base}.platform"
    return f"{base}.{tenant_id}"


def _dataset_name(asset_kind: str, asset_id: uuid.UUID) -> str:
    """Stable dataset identifier per asset. The format
    ``<kind>/<uuid>`` is opaque to OpenLineage but lets a
    triple-store admin click through to the underlying Lodge
    record."""
    return f"{asset_kind}/{asset_id}"


def build_run_event(
    *,
    event_type: str,
    run_id: uuid.UUID,
    job_name: str,
    tenant_id: Optional[uuid.UUID],
    output_asset_kind: Optional[str] = None,
    output_asset_id: Optional[uuid.UUID] = None,
    input_assets: Optional[list[tuple[str, uuid.UUID]]] = None,
    event_time: Optional[datetime] = None,
    settings: Any = None,
) -> dict[str, Any]:
    """Pure function — returns the OpenLineage RunEvent JSON
    shape. Caller serializes + ships.

    ``output_asset_kind`` + ``output_asset_id`` describe the
    asset this run produced (the typical materialization case).
    Set both to ``None`` for runs with no concrete output.

    ``input_assets`` is a list of ``(asset_kind, asset_id)``
    tuples for upstream datasets the run consumed. Empty list
    is valid (e.g. a connector sync from an external API has
    no Lodge-side inputs).

    ``event_time`` defaults to now-UTC. Tests pin a known time
    for deterministic snapshot comparisons.

    ``settings`` defaults to the module-level pydantic settings;
    tests override.
    """
    if event_type not in EVENT_TYPES:
        raise InvalidEventTypeError(
            f"event_type {event_type!r} must be one of {sorted(EVENT_TYPES)!r}"
        )
    cfg = settings if settings is not None else default_settings
    namespace = job_namespace(tenant_id, base=cfg.openlineage_namespace)
    when = event_time if event_time is not None else datetime.now(timezone.utc)
    # eventTime per spec: ISO 8601 with timezone designator.
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    event_time_iso = when.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")

    outputs: list[dict[str, Any]] = []
    if output_asset_kind is not None and output_asset_id is not None:
        outputs.append(
            {
                "namespace": namespace,
                "name": _dataset_name(output_asset_kind, output_asset_id),
            }
        )

    inputs: list[dict[str, Any]] = []
    for kind, asset_id in input_assets or []:
        inputs.append(
            {
                "namespace": namespace,
                "name": _dataset_name(kind, asset_id),
            }
        )

    return {
        "eventType": event_type,
        "eventTime": event_time_iso,
        "producer": cfg.openlineage_producer,
        "schemaURL": SCHEMA_URL,
        "run": {"runId": str(run_id)},
        "job": {
            "namespace": namespace,
            "name": job_name,
        },
        "inputs": inputs,
        "outputs": outputs,
    }


class OpenLineageEmitter:
    """Façade over ``build_run_event`` + injected HTTP poster.

    Construction is cheap. ``emit()`` short-circuits when the
    feature flag is off, so callers can wire the emitter in
    unconditionally and let operators flip the flag.
    """

    def __init__(
        self,
        *,
        poster: HttpPoster,
        settings: Any = None,
        timeout_seconds: float = 5.0,
    ) -> None:
        self._poster = poster
        self._settings = settings if settings is not None else default_settings
        self._timeout = timeout_seconds

    def emit(
        self,
        *,
        event_type: str,
        run_id: uuid.UUID,
        job_name: str,
        tenant_id: Optional[uuid.UUID],
        output_asset_kind: Optional[str] = None,
        output_asset_id: Optional[uuid.UUID] = None,
        input_assets: Optional[list[tuple[str, uuid.UUID]]] = None,
        event_time: Optional[datetime] = None,
    ) -> bool:
        """Emit one event. Returns True on successful 2xx
        dispatch; False on disabled / fail-open path. Never
        raises — a broken collector must not take down the
        materialization that triggered it.
        """
        if not self._settings.openlineage_enabled:
            return False
        endpoint = (self._settings.openlineage_endpoint or "").strip()
        if not endpoint:
            logger.warning(
                "openlineage emit skipped: enabled=true but endpoint is empty",
            )
            return False
        try:
            event = build_run_event(
                event_type=event_type,
                run_id=run_id,
                job_name=job_name,
                tenant_id=tenant_id,
                output_asset_kind=output_asset_kind,
                output_asset_id=output_asset_id,
                input_assets=input_assets,
                event_time=event_time,
                settings=self._settings,
            )
        except InvalidEventTypeError:
            # Caller passed garbage; surface in logs but don't
            # raise — emission is auxiliary.
            logger.exception("openlineage build_run_event failed")
            return False

        url = f"{endpoint.rstrip('/')}/api/v1/lineage"
        headers = {"Content-Type": "application/json"}
        api_key = (self._settings.openlineage_api_key or "").strip()
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        try:
            status_code, error = self._poster.post(
                url,
                json_body=event,
                headers=headers,
                timeout=self._timeout,
            )
        except Exception:  # pragma: no cover — protocol forbids raises
            logger.exception("openlineage poster raised; treating as transport failure")
            return False
        if error is not None:
            logger.warning(
                "openlineage dispatch failed: status=%s error=%s url=%s",
                status_code,
                error,
                url,
            )
            return False
        if status_code is None or not (200 <= status_code < 300):
            logger.warning(
                "openlineage dispatch returned non-2xx: status=%s url=%s",
                status_code,
                url,
            )
            return False
        return True


__all__ = [
    "EVENT_TYPE_ABORT",
    "EVENT_TYPE_COMPLETE",
    "EVENT_TYPE_FAIL",
    "EVENT_TYPE_START",
    "EVENT_TYPES",
    "HttpPoster",
    "InvalidEventTypeError",
    "OpenLineageEmitter",
    "SCHEMA_URL",
    "build_run_event",
    "job_namespace",
]
