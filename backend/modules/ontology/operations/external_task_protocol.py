"""Bounded authenticated client for external ontology tasks."""

from __future__ import annotations

import json
import math
import uuid
from collections.abc import Callable, Iterable
from datetime import datetime
from typing import Annotated, Any, BinaryIO, Literal
from urllib.parse import quote

import httpx
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from backend.config.external_tasks import ExternalTaskEndpoint
from backend.core.io.http_body import bounded_request_headers, iter_bounded_body
from backend.modules.ontology.operations.errors import OperationValidationError

PROTOCOL_VERSION = "lodge.external-task.v1"
MAX_OBSERVATIONS_PER_RESPONSE = 500
MAX_RESPONSE_BYTES = 512 * 1024


class ExternalTaskIdentityCandidate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    entity_id: uuid.UUID
    likelihood: float = Field(ge=0, le=1)


class ExternalTaskTimedObservationBase(BaseModel):
    model_config = ConfigDict(extra="forbid")

    frame_entity_id: uuid.UUID
    observer_entity_id: uuid.UUID | None = None
    observed_at: datetime
    confidence: float | None = Field(default=None, ge=0, le=1)

    @field_validator("observed_at")
    @classmethod
    def _timezone_required(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("external observation timestamps must include a timezone")
        return value


class ExternalTaskObservationBase(ExternalTaskTimedObservationBase):
    position_m: tuple[float, float, float]
    orientation_quaternion_xyzw: tuple[float, float, float, float] = (0.0, 0.0, 0.0, 1.0)

    @field_validator("position_m", "orientation_quaternion_xyzw")
    @classmethod
    def _finite_vector(cls, value: tuple[float, ...]) -> tuple[float, ...]:
        if not all(math.isfinite(component) for component in value):
            raise ValueError("external observations must contain finite vectors")
        return value


class ExternalTaskResolvedObservation(ExternalTaskObservationBase):
    observation_kind: Literal["resolved"] = "resolved"
    entity_id: uuid.UUID


class ExternalTaskAmbiguousObservation(ExternalTaskObservationBase):
    observation_kind: Literal["ambiguous"]
    detection_id: str = Field(min_length=1, max_length=128)
    identity_candidates: list[ExternalTaskIdentityCandidate] = Field(
        min_length=2,
        max_length=32,
    )

    @field_validator("identity_candidates")
    @classmethod
    def _unique_candidates(
        cls,
        value: list[ExternalTaskIdentityCandidate],
    ) -> list[ExternalTaskIdentityCandidate]:
        entity_ids = [candidate.entity_id for candidate in value]
        if len(entity_ids) != len(set(entity_ids)):
            raise ValueError("ambiguous observations cannot repeat identity candidates")
        return value


class ExternalTaskCoverageObservation(ExternalTaskTimedObservationBase):
    observation_kind: Literal["coverage"]
    observer_entity_id: uuid.UUID
    origin_m: tuple[float, float, float]
    endpoint_m: tuple[float, float, float]
    terminal_kind: Literal["clear", "occupied"]

    @field_validator("origin_m", "endpoint_m")
    @classmethod
    def _finite_coverage_vector(cls, value: tuple[float, ...]) -> tuple[float, ...]:
        if not all(math.isfinite(component) for component in value):
            raise ValueError("external coverage observations must contain finite vectors")
        return value

    @model_validator(mode="after")
    def _bounded_nonzero_ray(self) -> ExternalTaskCoverageObservation:
        length = math.dist(self.origin_m, self.endpoint_m)
        if not 0 < length <= 1_000:
            raise ValueError("external coverage rays must be above zero and at most 1000 metres")
        return self


ExternalTaskObservation = Annotated[
    ExternalTaskResolvedObservation
    | ExternalTaskAmbiguousObservation
    | ExternalTaskCoverageObservation,
    Field(discriminator="observation_kind"),
]


class ExternalTaskStatus(BaseModel):
    model_config = ConfigDict(extra="forbid")

    protocol_version: Literal["lodge.external-task.v1"]
    task_id: str = Field(min_length=1, max_length=128)
    status: Literal["queued", "running", "succeeded", "failed", "cancelled"]
    cursor: int = Field(default=0, ge=0)
    has_more: bool = False
    stage: str | None = Field(default=None, max_length=64)
    detail: str | None = Field(default=None, max_length=1024)
    observations: list[ExternalTaskObservation] = Field(
        default_factory=list, max_length=MAX_OBSERVATIONS_PER_RESPONSE
    )
    result: dict[str, Any] = Field(default_factory=dict)
    error: str | None = Field(default=None, max_length=4096)

    @model_validator(mode="before")
    @classmethod
    def _default_legacy_observation_kind(cls, value: Any) -> Any:
        if not isinstance(value, dict) or not isinstance(value.get("observations"), list):
            return value
        observations = []
        for observation in value["observations"]:
            if isinstance(observation, dict) and "observation_kind" not in observation:
                observation = {"observation_kind": "resolved", **observation}
            observations.append(observation)
        return {**value, "observations": observations}

    @field_validator("result")
    @classmethod
    def _bounded_result(cls, value: dict[str, Any]) -> dict[str, Any]:
        if len(json.dumps(value, separators=(",", ":"), sort_keys=True)) > 64 * 1024:
            raise ValueError("external task result exceeds 64 KiB")
        return value


class ExternalTaskInputReceipt(BaseModel):
    model_config = ConfigDict(extra="forbid")

    protocol_version: Literal["lodge.external-task.v1"]
    task_id: str = Field(min_length=1, max_length=128)
    name: str = Field(min_length=1, max_length=128)
    size_bytes: int = Field(gt=0)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class ExternalTaskClient:
    def __init__(self, endpoint: ExternalTaskEndpoint):
        self._artifact_timeout = httpx.Timeout(endpoint.artifact_transfer_timeout_seconds)
        self._client = httpx.Client(
            base_url=endpoint.url,
            headers=bounded_request_headers(
                {"Authorization": f"Bearer {endpoint.token.get_secret_value()}"}
            ),
            timeout=httpx.Timeout(10.0),
            trust_env=False,
        )

    def __enter__(self) -> ExternalTaskClient:
        self._client.__enter__()
        return self

    def __exit__(self, _exc_type: object, _exc: object, _traceback: object) -> None:
        self._client.close()

    def submit(self, payload: dict[str, Any]) -> ExternalTaskStatus:
        return self._request("POST", "/v1/tasks", json=payload)

    def upload_input(
        self,
        *,
        task_id: str,
        artifact: dict[str, Any],
        source: Iterable[bytes],
    ) -> ExternalTaskInputReceipt:
        name = str(artifact["name"])
        size_bytes = int(artifact["size_bytes"])
        sha256 = str(artifact["sha256"])
        headers = {
            "Content-Length": str(size_bytes),
            "Content-Type": str(artifact["content_type"]),
            "X-Lodge-Content-SHA256": sha256,
        }
        path = f"/v1/task-inputs/{quote(task_id, safe='')}/{quote(name, safe='')}"
        try:
            with self._client.stream(
                "PUT",
                path,
                headers=headers,
                content=source,
                timeout=self._artifact_timeout,
            ) as response:
                response.raise_for_status()
                receipt = ExternalTaskInputReceipt.model_validate_json(
                    _bounded_response_body(response)
                )
        except (httpx.HTTPError, ValueError) as exc:
            raise OperationValidationError(f"external task input upload failed: {exc}") from exc
        if (
            receipt.task_id != task_id
            or receipt.name != name
            or receipt.size_bytes != size_bytes
            or receipt.sha256 != sha256
        ):
            raise OperationValidationError("external task endpoint changed input identity")
        return receipt

    def status(self, task_id: str, *, after: int) -> ExternalTaskStatus:
        return self._request(
            "GET", f"/v1/tasks/{quote(task_id, safe='')}", params={"after": str(after)}
        )

    def download_output(
        self,
        *,
        task_id: str,
        artifact: dict[str, Any],
        destination: BinaryIO,
        cancel_check: Callable[[], None] | None = None,
    ) -> int:
        name = str(artifact["name"])
        expected_size = int(artifact["size_bytes"])
        expected_hash = str(artifact["sha256"])
        path = f"/v1/task-outputs/{quote(task_id, safe='')}/{quote(name, safe='')}"
        try:
            with self._client.stream("GET", path, timeout=self._artifact_timeout) as response:
                response.raise_for_status()
                if response.headers.get("X-Lodge-Content-SHA256") != expected_hash:
                    raise ValueError("external task output hash header changed")
                if response.headers.get("Content-Type") != artifact["content_type"]:
                    raise ValueError("external task output content type changed")
                if int(response.headers.get("Content-Length", "-1")) != expected_size:
                    raise ValueError("external task output size header changed")
                written = 0
                for chunk in iter_bounded_body(response, expected_size):
                    if cancel_check is not None:
                        cancel_check()
                    if written + len(chunk) > expected_size:
                        raise ValueError("external task output exceeded its declared size")
                    count = destination.write(chunk)
                    if count != len(chunk):
                        raise ValueError("external task output destination write was incomplete")
                    written += count
        except (httpx.HTTPError, ValueError) as exc:
            raise OperationValidationError(f"external task output download failed: {exc}") from exc
        if written != expected_size:
            raise OperationValidationError("external task output download was incomplete")
        return written

    def cancel(self, task_id: str) -> ExternalTaskStatus:
        return self._request("POST", f"/v1/tasks/{quote(task_id, safe='')}/cancel")

    def _request(self, method: str, path: str, **kwargs: Any) -> ExternalTaskStatus:
        try:
            with self._client.stream(method, path, **kwargs) as response:
                response.raise_for_status()
                return ExternalTaskStatus.model_validate_json(_bounded_response_body(response))
        except (httpx.HTTPError, ValueError) as exc:
            raise OperationValidationError(f"external task endpoint request failed: {exc}") from exc


def _bounded_response_body(response: httpx.Response) -> bytes:
    content_length = response.headers.get("content-length")
    if content_length is not None:
        try:
            declared_length = int(content_length)
        except ValueError as exc:
            raise ValueError("external task endpoint returned an invalid Content-Length") from exc
        if declared_length > MAX_RESPONSE_BYTES:
            raise ValueError("external task endpoint response exceeds 512 KiB")
    body = bytearray()
    for chunk in iter_bounded_body(response, MAX_RESPONSE_BYTES):
        if len(body) + len(chunk) > MAX_RESPONSE_BYTES:
            raise ValueError("external task endpoint response exceeds 512 KiB")
        body.extend(chunk)
    return bytes(body)


__all__ = [
    "ExternalTaskClient",
    "ExternalTaskInputReceipt",
    "ExternalTaskStatus",
    "PROTOCOL_VERSION",
]
