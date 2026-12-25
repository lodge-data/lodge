from __future__ import annotations

import io

import httpx
import pytest

from backend.config.external_tasks import ExternalTaskEndpoint
from backend.modules.ontology.operations.errors import OperationValidationError
from backend.modules.ontology.operations.external_task_protocol import (
    MAX_RESPONSE_BYTES,
    ExternalTaskClient,
    _bounded_response_body,
)
from backend.tests.support.decompression_bomb import (
    PEAK_BUDGET_BYTES,
    bomb_response,
    gzip_bomb,
    traced_peak,
)


def test_external_task_response_body_rejects_declared_oversize() -> None:
    response = httpx.Response(
        200,
        headers={"Content-Length": str(MAX_RESPONSE_BYTES + 1)},
        content=b"{}",
    )

    with pytest.raises(ValueError, match="exceeds 512 KiB"):
        _bounded_response_body(response)


def test_external_task_response_body_rejects_streamed_oversize() -> None:
    response = httpx.Response(
        200,
        content=b"x" * (MAX_RESPONSE_BYTES + 1),
    )
    response.headers.pop("Content-Length", None)

    with pytest.raises(ValueError, match="exceeds 512 KiB"):
        _bounded_response_body(response)


def _external_task_client(handler) -> ExternalTaskClient:
    client = ExternalTaskClient(
        ExternalTaskEndpoint(url="https://tasks.example.com", token="t" * 40)
    )
    client._client = httpx.Client(
        base_url="https://tasks.example.com",
        headers=client._client.headers,
        transport=httpx.MockTransport(handler),
    )
    return client


def test_external_task_status_refuses_a_gzip_bomb_without_decoding_it() -> None:
    accept_encodings: list[str | None] = []

    def handler(request: httpx.Request) -> httpx.Response:
        accept_encodings.append(request.headers.get("accept-encoding"))
        return bomb_response(request, asynchronous=False)

    client = _external_task_client(handler)

    outcome, peak = traced_peak(lambda: client.status("task-1", after=0))

    assert isinstance(outcome, OperationValidationError)
    assert "exceeds 512 KiB" in str(outcome)
    assert peak < PEAK_BUDGET_BYTES
    assert accept_encodings == ["gzip, deflate"]


def test_external_task_output_download_refuses_a_gzip_bomb_without_decoding_it() -> None:
    compressed_size = len(gzip_bomb())
    sha256 = "0" * 64

    def handler(request: httpx.Request) -> httpx.Response:
        return bomb_response(
            request,
            asynchronous=False,
            headers={
                "content-type": "application/octet-stream",
                "content-length": str(compressed_size),
                "x-lodge-content-sha256": sha256,
            },
        )

    client = _external_task_client(handler)
    artifact = {
        "name": "out.bin",
        "size_bytes": compressed_size,
        "sha256": sha256,
        "content_type": "application/octet-stream",
    }

    outcome, peak = traced_peak(
        lambda: client.download_output(
            task_id="task-1", artifact=artifact, destination=io.BytesIO()
        )
    )

    assert isinstance(outcome, OperationValidationError)
    assert "exceeded its declared size" in str(outcome)
    assert peak < PEAK_BUDGET_BYTES
