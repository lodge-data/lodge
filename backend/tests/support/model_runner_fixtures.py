"""A project with an approved video events model, a video, a context table, and a
self-hosted compute profile and policy, built through the public API where it can be."""

from __future__ import annotations

import gzip
import io
import json
import tarfile
import uuid
from dataclasses import dataclass
from typing import Any

import pandas as pd
import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.modeling.lifecycle import ModelComputePolicy, ModelComputeProfile
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.video import VideoAsset
from backend.tests.api.admin.duckdb_query_layer_test_helpers import ingest
from backend.tests.support.model_bundle_jobs import BundleJobOutcome, register_bundle

MANIFEST: dict[str, Any] = {
    "schema_version": 1,
    "entrypoint": ["python", "-m", "possessions"],
    "inputs": {"prediction": "video", "context": "datatable"},
    "outputs": {"predictions": {"format": "parquet"}},
}


CARD = (
    b"# Possessions\n\nFinds possessions and half-court crossings in a game video.\n\n"
    b"## How to use it\n\nRun on a game video with its plays table.\n"
)


def bundle_bytes(
    manifest: dict[str, Any] | None = MANIFEST, extra: bytes = b"", card: bytes | None = CARD
) -> bytes:
    """A deterministic .tar.gz bundle (fixed gzip timestamp), so equal inputs hash equal."""

    buffer = io.BytesIO()
    with (
        gzip.GzipFile(fileobj=buffer, mode="wb", mtime=0) as compressed,
        tarfile.open(fileobj=compressed, mode="w") as archive,
    ):
        members = [("possessions/__main__.py", b"print('hello')\n" + extra)]
        if manifest is not None:
            members.append(("lodge-model.json", json.dumps(manifest).encode()))
        if card is not None:
            members.append(("MODEL_CARD.md", card))
        for name, data in members:
            info = tarfile.TarInfo(name)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
    return buffer.getvalue()


def upload_file(
    client: TestClient, project: Project, name: str, data: bytes, content_type: str
) -> str:
    response = client.post(
        f"/api/projects/{project.id}/files/upload",
        files={"file": (name, data, content_type)},
    )
    assert response.status_code == 200, response.text
    return response.json()["id"]


def create_video_model(client: TestClient, project: Project, name: str = "Possessions") -> dict:
    response = client.post(
        f"/api/projects/{project.id}/models",
        json={"name": name, "task_type": "video_events", "description": "Per-possession events"},
    )
    assert response.status_code == 201, response.text
    return response.json()


def register(client: TestClient, model_id: str, file_id: str) -> BundleJobOutcome:
    """Register a bundle through its job; the outcome reads like the version response."""

    return register_bundle(client, model_id, file_id)


VIDEO_BYTES = bytes(range(256)) * 64  # 16 KiB of distinguishable bytes
RUNNER_LABEL = "gpu-5090"


@dataclass
class VideoWorld:
    model: dict[str, Any]
    version: dict[str, Any]
    video: VideoAsset
    video_file_id: str
    context: DataTable
    profile: ModelComputeProfile
    policy: ModelComputePolicy

    def run_body(self, *, context: bool = True, **overrides: Any) -> dict[str, Any]:
        inputs: list[dict[str, Any]] = [
            {"role": "prediction", "kind": "video", "video_id": str(self.video.id)}
        ]
        if context:
            inputs.append(
                {
                    "role": "context",
                    "table_id": str(self.context.id),
                    "transaction_id": str(self.context.live_transaction_id),
                }
            )
        body: dict[str, Any] = {
            "run_kind": "batch_predict",
            "compute_profile_id": str(self.profile.id),
            "max_runtime_seconds": 3600,
            "source_model_version_id": self.version["id"],
            "inputs": inputs,
            "parameters": {"confidence_floor": "strict"},
        }
        body.update(overrides)
        return body


def self_hosted_profile(
    session: Session, project: Project, actor: User, *, label: str = RUNNER_LABEL
) -> tuple[ModelComputeProfile, ModelComputePolicy]:
    profile = ModelComputeProfile(
        tenant_id=project.tenant_id,
        name=f"runner-{uuid.uuid4().hex[:8]}",
        display_name="Gym GPU",
        provider="self_hosted",
        region="self-hosted",
        instance_type="rtx-5090",
        quota_name="self-hosted",
        cores_per_instance=16,
        gpu_count_per_instance=1,
        max_instances=1,
        max_runtime_seconds=14_400,
        hourly_rate_microusd=900_000,
        environment_id=f"runner-label:{label}",
        code_id="model-version-artifact",
        runner_kind="approved_custom",
        created_by=actor.id,
    )
    policy = ModelComputePolicy(
        tenant_id=project.tenant_id,
        project_id=project.id,
        monthly_budget_microusd=100_000_000,
        per_run_limit_microusd=50_000_000,
        max_concurrent_runs=4,
        max_concurrent_gpu_runs=4,
        allowed_profile_ids=[str(profile.id)],
        allowed_regions=["self-hosted"],
        updated_by=actor.id,
    )
    session.add_all([profile, policy])
    session.commit()
    session.refresh(profile)
    session.refresh(policy)
    return profile, policy


def video_world(client: TestClient, session: Session, project: Project, actor: User) -> VideoWorld:
    model = create_video_model(client, project, name=f"Possessions {uuid.uuid4().hex[:6]}")
    bundle_id = upload_file(
        client, project, "possessions.tar.gz", bundle_bytes(), "application/gzip"
    )
    version = register(client, model["id"], bundle_id).json()
    approved = client.post(
        f"/api/models/{model['id']}/versions/{version['id']}/approve",
        json={"note": "Reviewed on labelled games"},
    )
    assert approved.status_code == 200, approved.text
    video_file_id = upload_file(client, project, "game.mp4", VIDEO_BYTES, "video/mp4")
    video = VideoAsset(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Game 1",
        source_file_id=uuid.UUID(video_file_id),
        content_type="video/mp4",
        size_bytes=len(VIDEO_BYTES),
        duration_seconds=5400.0,
        created_by=actor.id,
    )
    session.add(video)
    session.commit()
    session.refresh(video)
    context = ingest(
        session,
        project,
        pd.DataFrame({"period": [1, 2], "clock": ["20:00", "19:41"], "event": ["tip", "make"]}),
        f"play_by_play_{uuid.uuid4().hex[:6]}",
    )
    profile, policy = self_hosted_profile(session, project, actor)
    return VideoWorld(
        model=model,
        version=approved.json(),
        video=video,
        video_file_id=video_file_id,
        context=context,
        profile=profile,
        policy=policy,
    )


__all__ = [
    "MANIFEST",
    "bundle_bytes",
    "create_video_model",
    "register",
    "upload_file",
    "RUNNER_LABEL",
    "VIDEO_BYTES",
    "VideoWorld",
    "self_hosted_profile",
    "video_world",
]


class RunnerHarness:
    """Drives a self-hosted run: the API, the lifecycle actors, and one runner."""

    def __init__(self, client: TestClient, session: Session, monkeypatch: Any, world: VideoWorld):
        from contextlib import contextmanager

        from backend.modules.modeling.runner_registry import register_runner
        from backend.workers import modeling

        self.client = client
        self.session = session
        self.world = world
        self.messages: list[tuple[uuid.UUID, str | None, str, float]] = []

        depth = 0

        @contextmanager
        def same_session():
            from sqlalchemy import text

            from backend.tests.support.test_database import RUNTIME_ROLE
            from backend.workers.access_context import system_access_active

            nonlocal depth
            previous = session.scalar(text("SELECT current_setting('role')"))
            role = "NONE" if system_access_active() else f'"{RUNTIME_ROLE}"'
            session.execute(text(f"SET ROLE {role}"))
            depth += 1
            try:
                yield session
            finally:
                depth -= 1
                if depth == 0:
                    session.rollback()
                restore = "NONE" if previous == "none" else f'"{RUNTIME_ROLE}"'
                session.execute(text(f"SET ROLE {restore}"))
                if depth == 0:
                    # Keep the restored role when a later request rolls back.
                    session.commit()

        monkeypatch.setattr(modeling.runtime, "get_session", same_session)
        monkeypatch.setattr(
            modeling,
            "send_model_run_message",
            lambda row_id, status, token, *, delay_seconds=0: self.messages.append(
                (row_id, status, token, delay_seconds)
            ),
        )
        monkeypatch.setattr("backend.api.modeling.routes.dispatch_model_run", self._dispatch)
        monkeypatch.setattr("backend.api.modeling.runner_routes.dispatch_model_run", self._dispatch)
        self._same_session = same_session
        runner, token = register_runner(
            session,
            tenant_id=world.profile.tenant_id,
            name=f"gym-{uuid.uuid4().hex[:6]}",
            labels=[RUNNER_LABEL, "cuda12"],
            actor_id=world.profile.created_by,
        )
        session.commit()
        self.runner = runner
        self.token = token

    def _dispatch(self, run_id: uuid.UUID, **_kwargs: Any) -> bool:
        from backend.workers import modeling

        return modeling.dispatch_model_run(run_id, session_factory=self._same_session)

    def admit(self, **overrides: Any) -> uuid.UUID:
        response = self.client.post(
            f"/api/models/{self.world.model['id']}/runs", json=self.world.run_body(**overrides)
        )
        assert response.status_code == 202, response.text
        return uuid.UUID(response.json()["id"])

    def step(self) -> None:
        """Deliver the oldest queued lifecycle message to its actor."""

        from backend.workers import modeling

        run_id, status, token, _delay = self.messages.pop(0)
        actor = modeling.submit_model_run if status == "queued" else modeling.reconcile_model_run
        import os
        from types import SimpleNamespace
        from unittest.mock import patch

        from backend.core.middleware.principal_context import principal_scope
        from backend.core.middleware.tenant_context import tenant_scope
        from backend.workers import access_context

        # The production middleware applies the actor's reviewed access policy,
        # so a principal actor runs as its recovered owner exactly as deployed.
        middleware = access_context.WorkerAccessMiddleware()
        message = SimpleNamespace(
            actor_name=actor.actor_name,
            args=(str(run_id), token),
            options={},
            fail=lambda: None,
        )
        with (
            principal_scope(None),
            tenant_scope(None),
            patch.object(access_context, "_worker_pid", os.getpid()),
        ):
            middleware.before_process_message(None, message)
            try:
                actor.fn(str(run_id), token)
            finally:
                middleware.after_process_message(None, message)

    def settle(self) -> None:
        """Deliver every queued message once (not the successors they schedule)."""

        for _ in range(len(self.messages)):
            self.step()

    def runner_headers(self, token: str | None = None) -> dict[str, str]:
        return {"Authorization": f"Bearer {token or self.token}"}

    def call(self, method: str, path: str, *, token: str | None = None, **kwargs: Any):
        saved = self.client.headers.pop("Authorization", None)
        try:
            headers = {**self.runner_headers(token), **kwargs.pop("headers", {})}
            return self.client.request(
                method, f"/api/model-runners{path}", headers=headers, **kwargs
            )
        finally:
            if saved is not None:
                self.client.headers["Authorization"] = saved

    def anonymous_get(self, url: str, **headers: str):
        saved = self.client.headers.pop("Authorization", None)
        try:
            return self.client.get(url, headers=headers)
        finally:
            if saved is not None:
                self.client.headers["Authorization"] = saved

    def claim(self, labels: list[str] | None = None):
        return self.call(
            "POST",
            "/claim",
            json={"labels": labels or [RUNNER_LABEL], "runner_version": "1.0.0"},
        )

    def heartbeat(self, run_id: uuid.UUID, lease: str, **progress: Any):
        return self.call(
            "POST",
            f"/runs/{run_id}/heartbeat",
            json={"lease_token": lease, "phase": "inference", "progress": progress},
        )

    def upload(self, run_id: uuid.UUID, lease: str, data: bytes, name: str = "predictions.parquet"):
        return self.call(
            "PUT",
            f"/runs/{run_id}/outputs/{name}",
            content=data,
            headers={"X-Lodge-Lease-Token": lease, "Content-Type": "application/octet-stream"},
        )

    def complete(self, run_id: uuid.UUID, lease: str, status: str = "succeeded", **body: Any):
        return self.call(
            "POST",
            f"/runs/{run_id}/complete",
            json={"lease_token": lease, "status": status, **body},
        )


def predictions_parquet(rows: int = 3) -> bytes:
    import pyarrow as pa
    import pyarrow.parquet as pq

    table = pa.table(
        {
            "possession": list(range(1, rows + 1)),
            "start_seconds": [12.5 * index for index in range(rows)],
            "outcome": ["make", "miss", "turnover"][:rows] + ["make"] * max(0, rows - 3),
        }
    )
    buffer = io.BytesIO()
    pq.write_table(table, buffer)
    return buffer.getvalue()


def result_manifest(run_id: uuid.UUID, model_id: str, data: bytes, **overrides: Any) -> dict:
    import hashlib

    predictions = {
        "filename": "predictions.parquet",
        "sha256": hashlib.sha256(data).hexdigest(),
        "size_bytes": len(data),
        "row_count": 3,
        "columns": ["possession", "start_seconds", "outcome"],
    }
    predictions.update(overrides)
    return {
        "schema_version": 1,
        "status": "succeeded",
        "run_id": str(run_id),
        "model_id": model_id,
        "run_kind": "batch_predict",
        "predictions": predictions,
    }


class FakeJobs:
    """Azure Container Apps Jobs, in memory: starts, statuses, and stops of runner executions."""

    def __init__(self) -> None:
        self.started: list[str] = []
        self.stopped: list[tuple[str, str]] = []
        self.status_reads = 0
        self.status = "Running"
        self.start_error: Exception | None = None
        self.status_error: Exception | None = None
        self.stop_error: Exception | None = None

    def start_execution(self, job_name: str) -> str:
        if self.start_error is not None:
            raise self.start_error
        self.started.append(job_name)
        return f"{job_name}-exec{len(self.started)}"

    def get_execution_status(self, job_name: str, execution_name: str) -> str:
        self.status_reads += 1
        if self.status_error is not None:
            raise self.status_error
        return self.status

    def stop_execution(self, job_name: str, execution_name: str) -> None:
        self.stopped.append((job_name, execution_name))
        if self.stop_error is not None:
            raise self.stop_error


@pytest.fixture
def fake_jobs(monkeypatch: pytest.MonkeyPatch) -> FakeJobs:
    """Replace the cloud runner's Azure Container Apps Jobs client; no network."""

    from backend.workers import model_run_cloud_runner

    fake = FakeJobs()
    monkeypatch.setattr(model_run_cloud_runner, "jobs_client", lambda: fake)
    return fake
