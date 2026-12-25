"""HTTP client for the Lodge model runner API, with bounded jittered retries."""

from __future__ import annotations

import random
import re
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import httpx

from . import __version__
from .config import RetryPolicy
from .errors import (
    LeaseLost,
    LodgeRequestError,
    LodgeUnauthorized,
    LodgeUnavailable,
    ProtocolError,
)
from .logs import get_logger, install_third_party_redaction

log = get_logger(__name__)
# httpx logs full request URLs, which include capability tokens.
install_third_party_redaction()

OUTPUT_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,63}$")
_UPLOAD_CHUNK_BYTES = 1024 * 1024
_ERROR_TEXT_PREVIEW_CHARS = 2000


def is_retryable_status(status_code: int) -> bool:
    return status_code == 429 or 500 <= status_code <= 599


def _retry_after_seconds(response: httpx.Response) -> float | None:
    value = response.headers.get("Retry-After")
    if value is None:
        return None
    try:
        seconds = float(value)
    except ValueError:
        return None
    return seconds if seconds >= 0 else None


def error_detail(response: httpx.Response) -> tuple[str | None, str]:
    """Extract (code, message) from a Lodge error body."""
    try:
        body = response.json()
    except ValueError:
        text = response.text
        if len(text) > _ERROR_TEXT_PREVIEW_CHARS:
            text = f"{text[:_ERROR_TEXT_PREVIEW_CHARS]} ... (response body preview, truncated)"
        return None, text or response.reason_phrase
    detail = body.get("detail") if isinstance(body, dict) else None
    if isinstance(detail, dict):
        code = detail.get("code")
        message = detail.get("message")
        return (code if isinstance(code, str) else None), str(message or "")
    if isinstance(detail, str):
        return None, detail
    return None, str(body)


class LodgeClient:
    """Talks to Lodge. API calls carry the runner token; capability URLs never do."""

    def __init__(
        self,
        base_url: str,
        token: str,
        retry: RetryPolicy,
        *,
        transport: httpx.BaseTransport | None = None,
        connect_timeout: float = 10.0,
        read_timeout: float = 60.0,
        rng: random.Random | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.retry = retry
        self._token = token
        self._rng = rng or random.Random()
        self._http = httpx.Client(
            transport=transport,
            timeout=httpx.Timeout(
                connect=connect_timeout, read=read_timeout, write=read_timeout, pool=connect_timeout
            ),
            headers={"User-Agent": f"lodge-runner-host/{__version__}"},
            follow_redirects=False,
        )

    def close(self) -> None:
        self._http.close()

    def __repr__(self) -> str:
        return f"LodgeClient(base_url={self.base_url!r})"

    # Retry plumbing -------------------------------------------------------

    def backoff_delay(self, attempt: int, retry_after: float | None = None) -> float:
        """Jittered exponential delay before retry number `attempt` (1-based)."""
        ceiling = min(self.retry.max_seconds, self.retry.base_seconds * (2 ** (attempt - 1)))
        delay = ceiling * self._rng.uniform(0.5, 1.0)
        if retry_after is not None:
            delay = max(delay, min(retry_after, self.retry.max_seconds))
        return delay

    def wait_before_retry(self, delay: float, interrupt: threading.Event | None) -> None:
        """Sleep before a retry; raise LodgeUnavailable if `interrupt` is set meanwhile."""
        if interrupt is None:
            time.sleep(delay)
            return
        if interrupt.wait(delay):
            raise LodgeUnavailable("retry interrupted because the caller is stopping")

    def _api_headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._token}"}

    def _request(
        self,
        method: str,
        path: str,
        what: str,
        *,
        json_body: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        content_factory: Callable[[], Iterator[bytes]] | None = None,
        interrupt: threading.Event | None = None,
    ) -> httpx.Response:
        all_headers = {**self._api_headers(), **(headers or {})}
        attempts = max(1, self.retry.attempts)
        for attempt in range(1, attempts + 1):
            retry_after: float | None = None
            try:
                response = self._http.request(
                    method,
                    self.base_url + path,
                    json=json_body,
                    content=content_factory() if content_factory is not None else None,
                    headers=all_headers,
                )
            except httpx.TransportError as exc:
                failure = f"{type(exc).__name__}: {exc}"
            else:
                if not is_retryable_status(response.status_code):
                    return response
                failure = f"HTTP {response.status_code}"
                retry_after = _retry_after_seconds(response)
            if attempt == attempts:
                raise LodgeUnavailable(f"{what} failed after {attempts} attempts: {failure}")
            delay = self.backoff_delay(attempt, retry_after)
            log.warning(
                "%s failed (%s); retrying in %.1fs (attempt %d of %d)",
                what,
                failure,
                delay,
                attempt,
                attempts,
            )
            self.wait_before_retry(delay, interrupt)
        raise AssertionError("unreachable")

    @staticmethod
    def _json_object(response: httpx.Response, what: str) -> dict[str, Any]:
        try:
            body = response.json()
        except ValueError as exc:
            raise ProtocolError(f"{what}: response is not JSON") from exc
        if not isinstance(body, dict):
            raise ProtocolError(f"{what}: response is not a JSON object")
        return body

    @staticmethod
    def _raise_for_run_status(response: httpx.Response) -> None:
        if response.status_code in (404, 409):
            code, _ = error_detail(response)
            raise LeaseLost(response.status_code, code)
        if response.status_code == 401:
            _, message = error_detail(response)
            raise LodgeUnauthorized(message)
        if response.status_code >= 300:
            code, message = error_detail(response)
            raise LodgeRequestError(response.status_code, code, message)

    # API calls ------------------------------------------------------------

    def claim(
        self,
        labels: list[str],
        runner_version: str,
        *,
        available: bool = True,
        inference_capabilities: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any] | None:
        """Ask for work. Returns the claim body, or None when there is nothing to do."""
        response = self._request(
            "POST",
            "/api/model-runners/claim",
            "claim",
            json_body={
                "labels": labels,
                "runner_version": runner_version,
                **({"available": False} if not available else {}),
                **(
                    {"inference_capabilities": inference_capabilities}
                    if inference_capabilities
                    else {}
                ),
            },
        )
        if response.status_code == 204:
            return None
        if response.status_code == 401:
            _, message = error_detail(response)
            raise LodgeUnauthorized(message)
        if response.status_code != 200:
            code, message = error_detail(response)
            raise LodgeRequestError(response.status_code, code, message)
        return self._json_object(response, "claim")

    def inference_request(self, request_id: str, action: str, body: dict) -> dict:
        """One bounded control request; a failed heartbeat is retried by the next beat."""
        if action not in {"heartbeat", "complete"}:
            raise ProtocolError("unknown inference control action")
        try:
            response = self._http.post(
                self.base_url + f"/api/model-runners/inference/{request_id}/{action}",
                json=body,
                headers=self._api_headers(),
                timeout=5,
            )
        except httpx.TransportError as exc:
            raise LodgeUnavailable("inference control request was unavailable") from exc
        self._raise_for_run_status(response)
        return self._json_object(response, "inference control")

    def heartbeat(
        self,
        run_id: str,
        lease_token: str,
        phase: str,
        progress: dict[str, Any],
        interrupt: threading.Event | None = None,
    ) -> bool:
        """Send a heartbeat; returns True when Lodge asks the run to cancel."""
        response = self._request(
            "POST",
            f"/api/model-runners/runs/{run_id}/heartbeat",
            "heartbeat",
            json_body={"lease_token": lease_token, "phase": phase, "progress": progress},
            interrupt=interrupt,
        )
        self._raise_for_run_status(response)
        body = self._json_object(response, "heartbeat")
        return body.get("cancel_requested") is True

    def send_metrics(self, run_id: str, lease_token: str, points: list[dict[str, Any]]) -> None:
        """Report per-step metric points for the run."""
        response = self._request(
            "POST",
            f"/api/model-runners/runs/{run_id}/metrics",
            "metrics",
            json_body={"lease_token": lease_token, "points": points},
        )
        self._raise_for_run_status(response)

    def upload_output(
        self, run_id: str, lease_token: str, name: str, path: Path, size_bytes: int
    ) -> dict[str, Any]:
        """Stream one output file from disk to Lodge."""
        if not OUTPUT_NAME_RE.fullmatch(name):
            raise ValueError(f"invalid output name {name!r}")

        def chunks() -> Iterator[bytes]:
            with path.open("rb") as handle:
                while chunk := handle.read(_UPLOAD_CHUNK_BYTES):
                    yield chunk

        response = self._request(
            "PUT",
            f"/api/model-runners/runs/{run_id}/outputs/{name}",
            f"upload of {name}",
            headers={
                "X-Lodge-Lease-Token": lease_token,
                "Content-Type": "application/octet-stream",
                "Content-Length": str(size_bytes),
            },
            content_factory=chunks,
        )
        self._raise_for_run_status(response)
        return self._json_object(response, f"upload of {name}")

    def complete(
        self,
        run_id: str,
        lease_token: str,
        status: str,
        result_manifest: dict[str, Any] | None,
        error_message: str | None,
    ) -> None:
        """Report the final run status."""
        response = self._request(
            "POST",
            f"/api/model-runners/runs/{run_id}/complete",
            "complete",
            json_body={
                "lease_token": lease_token,
                "status": status,
                "result_manifest": result_manifest,
                "error_message": error_message,
            },
        )
        self._raise_for_run_status(response)

    # Capability downloads -------------------------------------------------

    def capability_url(self, url: str) -> str:
        """Resolve a relative capability URL against the Lodge origin."""
        if not isinstance(url, str) or not url.startswith("/") or url.startswith("//"):
            raise ProtocolError("capability URL must be a path relative to the Lodge origin")
        return self.base_url + url

    @contextmanager
    def stream_capability(self, url: str, start: int) -> Iterator[httpx.Response]:
        """GET a capability URL without the runner token, optionally from byte `start`."""
        headers = {"Accept-Encoding": "identity"}
        if start > 0:
            headers["Range"] = f"bytes={start}-"
        with self._http.stream(
            "GET", self.capability_url(url), headers=headers, follow_redirects=True
        ) as response:
            yield response
