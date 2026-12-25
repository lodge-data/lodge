from __future__ import annotations

import asyncio
import json
import re
import time
from datetime import datetime, timezone
from typing import Any, Literal
from urllib.parse import urljoin, urlparse

import httpx
from pydantic import BaseModel, Field, ValidationError, field_validator, model_validator

from backend.config import settings

DeploymentStatus = Literal["operational", "degraded", "down", "unknown"]
ProbeState = Literal["ok", "warn", "fail"]

_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,62}$")
_DEFAULT_TIMEOUT_SECONDS = 5.0
_BUILD_INFO_PATH = "/api/admin/build-info"
# A plausible ``git rev-parse HEAD``: 7-64 hex chars. Fleet targets are
# remote services; a hostile one must not smuggle arbitrary strings
# into the snapshot/UI through this field.
_GIT_SHA_RE = re.compile(r"[0-9a-f]{7,64}")


class ManagedDeploymentConfig(BaseModel):
    slug: str
    name: str
    base_url: str
    environment: str = "production"
    region: str | None = None
    plan: str | None = None
    customer: str | None = None
    notes: str | None = None
    health_path: str = "/healthz/live"
    ready_path: str = "/healthz/ready"
    status_path: str = "/api/status"
    login_path: str = "/login"
    # Optional per-deployment API key (an ``exk_...`` key on the target
    # instance whose owner is an admin and whose scopes include
    # ``read:audit``). When set, the monitor also fetches the
    # authenticated /api/admin/build-info so the fleet view can show
    # what commit each deployment runs. Never echoed in snapshots.
    api_key: str | None = None

    @model_validator(mode="after")
    def _require_https_for_api_key(self) -> "ManagedDeploymentConfig":
        # The key rides as a Bearer header on every poll; an http://
        # base_url would ship it in cleartext. Loopback stays allowed
        # for dev/self-monitoring.
        if not self.api_key:
            return self
        parsed = urlparse(self.base_url)
        if parsed.scheme == "https" or parsed.hostname in {"localhost", "127.0.0.1", "::1"}:
            return self
        raise ValueError("api_key requires an https:// base_url (or loopback)")

    @field_validator("slug")
    @classmethod
    def _validate_slug(cls, value: str) -> str:
        value = value.strip().lower()
        if not _SLUG_RE.fullmatch(value):
            raise ValueError(
                "slug must be 1-63 lowercase letters, numbers, underscores, or hyphens"
            )
        return value

    @field_validator("name", "environment")
    @classmethod
    def _validate_label(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("value must not be empty")
        if len(value) > 120:
            raise ValueError("value is too long")
        return value

    @field_validator("base_url")
    @classmethod
    def _validate_base_url(cls, value: str) -> str:
        value = value.strip().rstrip("/")
        parsed = urlparse(value)
        if parsed.scheme not in {"http", "https"}:
            raise ValueError("base_url must use http:// or https://")
        if not parsed.hostname:
            raise ValueError("base_url must include a host")
        if parsed.username or parsed.password:
            raise ValueError("base_url must not embed credentials")
        if parsed.query or parsed.fragment:
            raise ValueError("base_url must not include query strings or fragments")
        return value

    @field_validator("health_path", "ready_path", "status_path", "login_path")
    @classmethod
    def _validate_path(cls, value: str) -> str:
        value = value.strip()
        parsed = urlparse(value)
        if parsed.scheme or parsed.netloc:
            raise ValueError("probe paths must be relative paths")
        if not parsed.path.startswith("/"):
            raise ValueError("probe paths must start with /")
        if parsed.query or parsed.fragment:
            raise ValueError("probe paths must not include query strings or fragments")
        if any(ord(ch) < 32 for ch in value):
            raise ValueError("probe paths must not contain control characters")
        if len(value) > 256:
            raise ValueError("probe path is too long")
        return value

    def url_for(self, path: str) -> str:
        return urljoin(f"{self.base_url}/", path.lstrip("/"))


class DeploymentProbeResult(BaseModel):
    name: str
    url: str
    state: ProbeState
    status_code: int | None = None
    latency_ms: int | None = None
    detail: str | None = None


class ManagedDeploymentRead(BaseModel):
    slug: str
    name: str
    base_url: str
    environment: str
    region: str | None
    plan: str | None
    customer: str | None
    notes: str | None
    status: DeploymentStatus
    checked_at: datetime
    checks: list[DeploymentProbeResult]
    # From the deployment's authenticated build-info endpoint; None when
    # the fleet entry has no api_key configured or the fetch failed.
    git_sha: str | None = None
    api_version: str | None = None


class ManagedDeploymentSummary(BaseModel):
    total: int
    operational: int
    degraded: int
    down: int
    unknown: int


class ManagedDeploymentLinks(BaseModel):
    sentry_url: str | None = None
    grafana_url: str | None = None
    uptime_url: str | None = None
    status_url: str | None = None


class ManagedDeploymentsSnapshot(BaseModel):
    checked_at: datetime
    summary: ManagedDeploymentSummary
    deployments: list[ManagedDeploymentRead]
    links: ManagedDeploymentLinks
    configuration_errors: list[str] = Field(default_factory=list)
    # The control plane's own deployed commit. It auto-deploys from
    # main, so this approximates main: a fleet git_sha differing from
    # it reads as "behind" in the UI.
    control_plane_git_sha: str | None = None


def load_managed_deployment_configs() -> tuple[list[ManagedDeploymentConfig], list[str]]:
    """Load monitored deployments from settings without failing app startup."""
    raw = settings.managed_deployments_json.strip()
    errors: list[str] = []
    if raw:
        try:
            parsed: Any = json.loads(raw)
        except json.JSONDecodeError as exc:
            return [], [f"managed_deployments_json is not valid JSON: {exc.msg}"]
        if isinstance(parsed, dict):
            parsed = parsed.get("deployments")
        if not isinstance(parsed, list):
            return [], ["managed_deployments_json must be a JSON list or object with deployments"]

        configs: list[ManagedDeploymentConfig] = []
        seen_slugs: set[str] = set()
        for index, item in enumerate(parsed):
            try:
                config = ManagedDeploymentConfig.model_validate(item)
            except ValidationError as exc:
                errors.append(f"deployment[{index}] invalid: {exc.errors()[0]['msg']}")
                continue
            if config.slug in seen_slugs:
                errors.append(f"deployment[{index}] duplicate slug {config.slug!r}")
                continue
            seen_slugs.add(config.slug)
            configs.append(config)
        return configs, errors

    frontend_url = settings.frontend_url.strip()
    if not frontend_url:
        return [], []

    try:
        return [
            ManagedDeploymentConfig(
                slug="current",
                name=settings.app_name,
                base_url=frontend_url,
                environment=settings.sentry_environment or "production",
            )
        ], []
    except ValidationError as exc:
        return [], [f"frontend_url cannot be used as managed deployment: {exc.errors()[0]['msg']}"]


async def collect_managed_deployments_snapshot() -> ManagedDeploymentsSnapshot:
    configs, errors = load_managed_deployment_configs()
    checked_at = datetime.now(timezone.utc)
    if not configs:
        return ManagedDeploymentsSnapshot(
            checked_at=checked_at,
            summary=ManagedDeploymentSummary(
                total=0,
                operational=0,
                degraded=0,
                down=0,
                unknown=0,
            ),
            deployments=[],
            links=_deployment_links(),
            configuration_errors=errors,
            control_plane_git_sha=settings.git_sha or None,
        )

    timeout = httpx.Timeout(_DEFAULT_TIMEOUT_SECONDS)
    async with httpx.AsyncClient(timeout=timeout, follow_redirects=False) as client:
        deployments = await asyncio.gather(
            *[_check_deployment(client, config, checked_at) for config in configs]
        )

    counts: dict[DeploymentStatus, int] = {
        "operational": 0,
        "degraded": 0,
        "down": 0,
        "unknown": 0,
    }
    for deployment in deployments:
        counts[deployment.status] += 1

    return ManagedDeploymentsSnapshot(
        checked_at=checked_at,
        summary=ManagedDeploymentSummary(
            total=len(deployments),
            operational=counts["operational"],
            degraded=counts["degraded"],
            down=counts["down"],
            unknown=counts["unknown"],
        ),
        deployments=deployments,
        links=_deployment_links(),
        configuration_errors=errors,
        control_plane_git_sha=settings.git_sha or None,
    )


async def _check_deployment(
    client: httpx.AsyncClient,
    config: ManagedDeploymentConfig,
    checked_at: datetime,
) -> ManagedDeploymentRead:
    *checks, build_result = await asyncio.gather(
        _probe(client, "health", config.url_for(config.health_path), "health"),
        _probe(client, "readiness", config.url_for(config.ready_path), "readiness"),
        _probe(client, "public_status", config.url_for(config.status_path), "public_status"),
        _probe(client, "login", config.url_for(config.login_path), "login"),
        _probe_build_info(client, config),
    )
    build_check, git_sha, api_version = build_result
    if build_check is not None:
        checks.append(build_check)
    states = [check.state for check in checks]
    if any(state == "fail" for state in states):
        status: DeploymentStatus = "down"
    elif any(state == "warn" for state in states):
        status = "degraded"
    else:
        status = "operational"

    return ManagedDeploymentRead(
        slug=config.slug,
        name=config.name,
        base_url=config.base_url,
        environment=config.environment,
        region=config.region,
        plan=config.plan,
        customer=config.customer,
        notes=config.notes,
        status=status,
        checked_at=checked_at,
        checks=checks,
        git_sha=git_sha,
        api_version=api_version,
    )


async def _timed_get(
    client: httpx.AsyncClient,
    name: str,
    url: str,
    *,
    failure_state: ProbeState,
    headers: dict[str, str] | None = None,
) -> tuple[httpx.Response, int] | DeploymentProbeResult:
    """GET with latency measurement; transport failures come back as a
    ready-made probe result in ``failure_state``."""
    started = time.perf_counter()
    try:
        response = await client.get(url, headers=headers)
    except httpx.TimeoutException:
        return DeploymentProbeResult(name=name, url=url, state=failure_state, detail="timeout")
    except httpx.RequestError as exc:
        return DeploymentProbeResult(
            name=name,
            url=url,
            state=failure_state,
            detail=exc.__class__.__name__,
        )
    return response, int((time.perf_counter() - started) * 1000)


async def _probe(
    client: httpx.AsyncClient,
    name: str,
    url: str,
    kind: Literal["health", "readiness", "public_status", "login"],
) -> DeploymentProbeResult:
    fetched = await _timed_get(client, name, url, failure_state="fail")
    if isinstance(fetched, DeploymentProbeResult):
        return fetched
    response, latency_ms = fetched
    if kind == "public_status":
        return _public_status_result(name, url, response, latency_ms)
    if kind == "login":
        state: ProbeState = "ok" if 200 <= response.status_code < 400 else "fail"
        detail = None if state == "ok" else f"unexpected HTTP {response.status_code}"
        return DeploymentProbeResult(
            name=name,
            url=url,
            state=state,
            status_code=response.status_code,
            latency_ms=latency_ms,
            detail=detail,
        )

    state = "ok" if response.status_code == 200 else "fail"
    detail = None if state == "ok" else f"unexpected HTTP {response.status_code}"
    return DeploymentProbeResult(
        name=name,
        url=url,
        state=state,
        status_code=response.status_code,
        latency_ms=latency_ms,
        detail=detail,
    )


async def _probe_build_info(
    client: httpx.AsyncClient,
    config: ManagedDeploymentConfig,
) -> tuple[DeploymentProbeResult | None, str | None, str | None]:
    """Fetch the deployment's authenticated build info.

    Returns ``(check, git_sha, api_version)``; ``(None, None, None)``
    when the fleet entry has no monitor key. A failure here is a
    monitoring-configuration problem (bad/revoked key, older deployment
    without the endpoint), not an outage, so the probe result caps at
    ``warn`` — it can mark the deployment degraded but never down.
    """
    if not config.api_key:
        return None, None, None
    url = config.url_for(_BUILD_INFO_PATH)
    fetched = await _timed_get(
        client,
        "build_info",
        url,
        failure_state="warn",
        headers={"Authorization": f"Bearer {config.api_key}"},
    )
    if isinstance(fetched, DeploymentProbeResult):
        return fetched, None, None
    response, latency_ms = fetched

    def warn(detail: str) -> tuple[DeploymentProbeResult, None, None]:
        return (
            DeploymentProbeResult(
                name="build_info",
                url=url,
                state="warn",
                status_code=response.status_code,
                latency_ms=latency_ms,
                detail=detail,
            ),
            None,
            None,
        )

    if response.status_code != 200:
        return warn(f"unexpected HTTP {response.status_code} (check the monitor api key)")
    try:
        payload = response.json()
    except ValueError:
        payload = None
    if not isinstance(payload, dict):
        return warn("build info response was not JSON")
    git_sha = payload.get("git_sha")
    if git_sha is not None and (not isinstance(git_sha, str) or not _GIT_SHA_RE.fullmatch(git_sha)):
        # Target-supplied data: a hostile deployment must not smuggle
        # arbitrary strings into the snapshot/UI.
        return warn("build info git_sha is not a plausible commit hash")
    version = payload.get("api_version")
    api_version = str(version)[:64] if version else None
    return (
        DeploymentProbeResult(
            name="build_info",
            url=url,
            state="ok",
            status_code=response.status_code,
            latency_ms=latency_ms,
        ),
        git_sha,
        api_version,
    )


def _public_status_result(
    name: str,
    url: str,
    response: httpx.Response,
    latency_ms: int,
) -> DeploymentProbeResult:
    if response.status_code != 200:
        return DeploymentProbeResult(
            name=name,
            url=url,
            state="fail",
            status_code=response.status_code,
            latency_ms=latency_ms,
            detail=f"unexpected HTTP {response.status_code}",
        )
    try:
        payload = response.json()
    except ValueError:
        return DeploymentProbeResult(
            name=name,
            url=url,
            state="warn",
            status_code=response.status_code,
            latency_ms=latency_ms,
            detail="status response was not JSON",
        )

    overall = payload.get("overall") if isinstance(payload, dict) else None
    if overall == "operational":
        state: ProbeState = "ok"
    elif overall == "degraded":
        state = "warn"
    elif overall == "down":
        state = "fail"
    else:
        state = "warn"

    detail = None if state == "ok" else f"overall={overall or 'unknown'}"
    return DeploymentProbeResult(
        name=name,
        url=url,
        state=state,
        status_code=response.status_code,
        latency_ms=latency_ms,
        detail=detail,
    )


def _deployment_links() -> ManagedDeploymentLinks:
    return ManagedDeploymentLinks(
        sentry_url=settings.managed_deployments_sentry_url or None,
        grafana_url=settings.managed_deployments_grafana_url or None,
        uptime_url=settings.managed_deployments_uptime_url or None,
        status_url=settings.managed_deployments_status_url or None,
    )
