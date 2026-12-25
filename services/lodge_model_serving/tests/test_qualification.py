"""Qualification stays bound to the requested deployment and execution."""

import uuid

from fastapi.testclient import TestClient

from lodge_model_serving.managed_app import app


def test_qualification_captures_only_the_current_prediction(monkeypatch):
    deployment = uuid.uuid4()
    version = uuid.uuid4()
    monkeypatch.setenv("LODGE_MODEL_DEPLOYMENT_ID", str(deployment))

    class Runtime:
        manifest = {"model_version_id": str(version)}

        def predict(self, rows, *, capture=None):
            if capture is not None:
                capture["first_pass_input_ids"] = [[len(rows[0]["left_text"])]]
            return [{"outcome": "distinct", "confidence": 0.9}], {}

    monkeypatch.setattr(app.state, "runtime", Runtime(), raising=False)
    client = TestClient(app)
    body = {
        "request_id": str(uuid.uuid4()),
        "deployment_id": str(deployment),
        "rows": [{"left_text": "left", "right_text": "right"}],
    }
    response = client.post("/qualification", json=body)
    assert response.status_code == 200
    assert response.json()["capture"] == {"first_pass_input_ids": [[4]]}
    assert response.json()["request_id"] == body["request_id"]
    body["deployment_id"] = str(uuid.uuid4())
    assert client.post("/qualification", json=body).status_code == 404
    body["deployment_id"] = str(deployment)
    assert "capture" not in client.post("/predict", json=body).json()
    body["rows"].append(body["rows"][0])
    assert client.post("/qualification", json=body).status_code == 413


def test_health_remains_responsive_during_inference(monkeypatch):
    import asyncio
    import threading

    import httpx

    deployment = uuid.uuid4()
    version = uuid.uuid4()
    monkeypatch.setenv("LODGE_MODEL_DEPLOYMENT_ID", str(deployment))
    monkeypatch.setattr(app.state, "runtime", None, raising=False)

    async def check(path, payload):
        started = threading.Event()
        release = threading.Event()

        class Runtime:
            manifest = {
                "model_version_id": str(version),
                "runtime": {"kind": "lodge_m3_resolver"},
            }
            runtime = None

            def __init__(self):
                self.runtime = self

            def predict(self, rows, *, capture=None):
                started.set()
                release.wait(timeout=2)
                return [{"outcome": "distinct", "confidence": 0.9}], {}

            def score(self, pairs):
                started.set()
                release.wait(timeout=2)
                return [{"outcome": "distinct", "confidence": 0.9}]

        app.state.runtime = Runtime()
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            pending = asyncio.create_task(client.post(path, json=payload))
            try:
                for _ in range(200):
                    if started.is_set():
                        break
                    await asyncio.sleep(0.01)
                assert started.is_set()
                health = await client.get("/health")
                assert health.status_code == 200
                assert health.json()["status"] == "ready"
                assert not pending.done(), "inference completed before the health check"
            finally:
                release.set()
                await pending

    prediction = {
        "request_id": str(uuid.uuid4()),
        "deployment_id": str(deployment),
        "rows": [{"left_text": "left", "right_text": "right"}],
    }
    for path, payload in (
        ("/predict", prediction),
        ("/qualification", prediction),
        ("/score", {"pairs": [["left", "right"]]}),
    ):
        asyncio.run(check(path, payload))


def test_predictions_remain_serialized_across_endpoints(monkeypatch):
    import asyncio
    import threading

    import httpx

    deployment = uuid.uuid4()
    monkeypatch.setenv("LODGE_MODEL_DEPLOYMENT_ID", str(deployment))
    entered = threading.Event()
    release = threading.Event()
    calls = []

    class Runtime:
        manifest = {
            "model_version_id": str(uuid.uuid4()),
            "runtime": {"kind": "lodge_m3_resolver"},
        }

        def __init__(self):
            self.runtime = self

        def predict(self, rows, *, capture=None):
            calls.append("predict")
            entered.set()
            release.wait(timeout=2)
            return [{"outcome": "distinct", "confidence": 0.9}], {}

        def score(self, pairs):
            calls.append("score")
            return [{"outcome": "distinct", "confidence": 0.9}]

    monkeypatch.setattr(app.state, "runtime", Runtime(), raising=False)

    async def check():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            prediction = asyncio.create_task(
                client.post(
                    "/predict",
                    json={
                        "request_id": str(uuid.uuid4()),
                        "deployment_id": str(deployment),
                        "rows": [{"left_text": "left", "right_text": "right"}],
                    },
                )
            )
            score = None
            try:
                for _ in range(200):
                    if entered.is_set():
                        break
                    await asyncio.sleep(0.01)
                assert entered.is_set()
                score = asyncio.create_task(
                    client.post("/score", json={"pairs": [["left", "right"]]})
                )
                await asyncio.sleep(0.05)
                assert calls == ["predict"]
            finally:
                release.set()
                await prediction
                if score is not None:
                    await score
            assert calls == ["predict", "score"]

    asyncio.run(check())
