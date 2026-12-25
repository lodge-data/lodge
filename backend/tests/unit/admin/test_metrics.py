import time
from collections.abc import Iterator

from fastapi import APIRouter, FastAPI
from fastapi.responses import StreamingResponse
from fastapi.testclient import TestClient

from backend.core.observability.metrics import configure_metrics


def test_metrics_are_route_safe_exact_and_stream_aware() -> None:
    app = FastAPI()
    configure_metrics(app)

    router = APIRouter()

    @router.post("/api/auth/login")
    def login_probe() -> dict[str, str]:
        return {"status": "ok"}

    app.include_router(router)

    @app.get("/api/telemetry-probe/{asset_id}")
    def telemetry_probe(asset_id: str) -> dict[str, str]:
        return {"asset_id": asset_id}

    @app.get("/api/telemetry-probe/stream/{stream_id}")
    def telemetry_stream(stream_id: str) -> StreamingResponse:
        del stream_id

        def events() -> Iterator[str]:
            yield "data: ready\n\n"
            time.sleep(0.2)
            yield "data: done\n\n"

        return StreamingResponse(events(), media_type="text/event-stream")

    client = TestClient(app)
    login_response = client.post("/api/auth/login")
    assert login_response.status_code == 200
    assert login_response.json() == {"status": "ok"}

    asset_id = "cccccccc-0000-4000-8000-000000000024"
    assert client.get(f"/api/telemetry-probe/{asset_id}").status_code == 200
    stream_started = time.monotonic()
    assert client.get("/api/telemetry-probe/stream/example").status_code == 200
    stream_elapsed = time.monotonic() - stream_started
    metrics = client.get("/metrics").text

    request_total = _metric_line(
        metrics,
        "http_requests_total",
        'handler="/api/telemetry-probe/{asset_id}"',
        'method="GET"',
        'status="200"',
    )
    assert request_total.endswith(" 1.0")
    assert asset_id not in metrics

    duration_sum = _metric_line(
        metrics,
        "http_request_duration_seconds_sum",
        'handler="/api/telemetry-probe/stream/{stream_id}"',
        'method="GET"',
    )
    response_start_duration = float(duration_sum.rsplit(" ", 1)[1])
    assert stream_elapsed >= 0.2
    assert response_start_duration <= stream_elapsed - 0.15


def _metric_line(metrics: str, prefix: str, *labels: str) -> str:
    return next(
        line
        for line in metrics.splitlines()
        if line.startswith(prefix) and all(label in line for label in labels)
    )
