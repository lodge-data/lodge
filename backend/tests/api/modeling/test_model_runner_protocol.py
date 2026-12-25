"""A self-hosted runner claims a video run, reports progress, uploads, and completes it.

The run is admitted through the API, staged by the lifecycle actor, claimed and
executed through the runner protocol, and finalized into a Data Table with
lineage from the video and the context table, exactly like an Azure ML batch
prediction.
"""

from __future__ import annotations

import hashlib
import io
import uuid

import pandas as pd
import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.models.access.users import User
from backend.models.assets.edges import AssetEdge
from backend.models.modeling.lifecycle import ModelRun
from backend.models.modeling.runners import ModelComputeRunner
from backend.models.projects.projects import Project
from backend.tests.support.model_runner_fixtures import (
    VIDEO_BYTES,
    RunnerHarness,
    bundle_bytes,
    predictions_parquet,
    result_manifest,
    video_world,
)

pytestmark = pytest.mark.integration


@pytest.fixture
def harness(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> RunnerHarness:
    world = video_world(admin_client, db_session, project, admin_user)
    return RunnerHarness(admin_client, db_session, monkeypatch, world)


def _staged_and_claimed(harness: RunnerHarness) -> tuple[uuid.UUID, dict]:
    run_id = harness.admit()
    harness.step()
    claimed = harness.claim()
    assert claimed.status_code == 200, claimed.text
    return run_id, claimed.json()


def _run(session: Session, run_id: uuid.UUID) -> ModelRun:
    session.expire_all()
    run = session.get(ModelRun, run_id)
    assert run is not None
    return run


def test_runner_executes_a_video_run_end_to_end(harness: RunnerHarness) -> None:
    session = harness.session
    run_id = harness.admit()
    assert harness.claim().status_code == 204  # not staged yet

    harness.step()
    staged = _run(session, run_id)
    assert (staged.status, staged.phase) == ("provisioning", "awaiting_runner")
    assert staged.progress["message"] == "Waiting for a GPU runner"
    assert harness.claim(["cuda11"]).status_code == 204

    claimed = harness.claim()
    assert claimed.status_code == 200, claimed.text
    body = claimed.json()
    assert harness.claim().status_code == 204  # exactly one owner
    assert body["run_id"] == str(run_id)
    assert body["heartbeat_interval_seconds"] == 15
    manifest = body["manifest"]
    assert manifest["runner_label"] == "gpu-5090"
    assert manifest["parameters"] == {"confidence_floor": "strict"}
    video, context = manifest["inputs"]
    assert video["kind"] == "video" and video["url"].startswith("/api/media/m1.")
    assert video["sha256"] == hashlib.sha256(VIDEO_BYTES).hexdigest()
    assert video["size_bytes"] == len(VIDEO_BYTES) and video["duration_seconds"] == 5400.0
    ranged = harness.anonymous_get(video["url"], Range="bytes=100-")
    assert ranged.status_code == 206 and ranged.content == VIDEO_BYTES[100:]
    table = harness.anonymous_get(context["url"])
    assert table.status_code == 200
    assert hashlib.sha256(table.content).hexdigest() == context["sha256"]
    assert pd.read_parquet(io.BytesIO(table.content))["event"].tolist() == ["tip", "make"]
    assert context["row_count"] == 2
    bundle = harness.anonymous_get(manifest["model_version"]["artifact_url"])
    assert bundle.content == bundle_bytes()
    assert (
        manifest["model_version"]["artifact_sha256"] == hashlib.sha256(bundle.content).hexdigest()
    )
    claimed_run = _run(session, run_id)
    assert claimed_run.phase == "runner_claimed"
    assert claimed_run.progress["message"].startswith("Starting on gym-")

    lease = body["lease_token"]
    beat = harness.heartbeat(run_id, lease, message="Tracking players", percent=40)
    assert beat.status_code == 200, beat.text
    assert beat.json()["cancel_requested"] is False
    running = _run(session, run_id)
    assert (running.status, running.phase) == ("running", "runner_running")
    assert running.started_at is not None
    assert running.progress["percent"] == 40
    assert running.progress["message"] == "Tracking players"

    data = predictions_parquet()
    uploaded = harness.upload(run_id, lease, data)
    assert uploaded.status_code == 200, uploaded.text
    assert uploaded.json()["sha256"] == hashlib.sha256(data).hexdigest()
    manifest_body = result_manifest(run_id, harness.world.model["id"], data)
    completed = harness.complete(run_id, lease, result_manifest=manifest_body)
    assert completed.status_code == 200, completed.text
    assert harness.complete(run_id, lease, result_manifest=manifest_body).status_code == 200

    harness.settle()
    done = _run(session, run_id)
    assert done.status == "succeeded", done.terminal_error_message
    assert done.output_datatable_id is not None
    assert done.cost_reconciliation_status == "reconciled"
    assert done.actual_cost_microusd == done.accrued_cost_microusd
    assert done.result_manifest_key is not None
    edges = session.exec(
        select(AssetEdge).where(AssetEdge.downstream_id == done.output_datatable_id)
    ).all()
    upstream = {(edge.upstream_kind, edge.upstream_id) for edge in edges}
    assert ("video", harness.world.video.id) in upstream
    assert ("datatable", harness.world.context.id) in upstream
    assert ("model", uuid.UUID(harness.world.model["id"])) in upstream
    assert harness.complete(run_id, lease, result_manifest=manifest_body).status_code == 200
    late = harness.heartbeat(run_id, lease)
    assert late.status_code == 409
    assert late.json()["detail"]["code"] == "run_finished"


def test_a_second_run_on_the_same_video_replaces_its_output_table(harness: RunnerHarness) -> None:
    outputs = []
    for _ in range(2):
        run_id, claim = _staged_and_claimed(harness)
        lease = claim["lease_token"]
        harness.heartbeat(run_id, lease)
        data = predictions_parquet()
        harness.upload(run_id, lease, data)
        harness.complete(
            run_id, lease, result_manifest=result_manifest(run_id, harness.world.model["id"], data)
        )
        harness.settle()
        outputs.append(_run(harness.session, run_id).output_datatable_id)
    assert outputs[0] is not None and outputs[0] == outputs[1]


def test_lease_and_tenant_are_enforced(harness: RunnerHarness) -> None:
    run_id, claim = _staged_and_claimed(harness)

    wrong_lease = harness.heartbeat(run_id, "0" * 32)
    assert wrong_lease.status_code == 409
    assert wrong_lease.json()["detail"]["code"] == "lease_lost"
    unknown = harness.heartbeat(uuid.uuid4(), claim["lease_token"])
    assert unknown.status_code == 404
    from backend.modules.modeling.runner_registry import register_runner

    other, other_token = register_runner(
        harness.session,
        tenant_id=harness.runner.tenant_id,
        name="second-box",
        labels=["gpu-5090"],
        actor_id=harness.runner.created_by,
    )
    harness.session.commit()
    stolen = harness.call(
        "POST",
        f"/runs/{run_id}/heartbeat",
        token=other_token,
        json={"lease_token": claim["lease_token"], "phase": "x", "progress": {}},
    )
    assert stolen.status_code == 409


def test_results_must_match_what_was_uploaded(harness: RunnerHarness) -> None:
    run_id, claim = _staged_and_claimed(harness)
    lease = claim["lease_token"]
    model_id = harness.world.model["id"]
    data = predictions_parquet()

    missing = harness.complete(
        run_id, lease, result_manifest=result_manifest(run_id, model_id, data)
    )
    assert missing.status_code == 422 and missing.json()["detail"]["code"] == "output_missing"
    harness.upload(run_id, lease, data)
    for overrides, code in (
        ({"sha256": "f" * 64}, "output_mismatch"),
        ({"row_count": 99}, "output_mismatch"),
        ({"columns": ["possession"]}, "output_mismatch"),
    ):
        response = harness.complete(
            run_id, lease, result_manifest=result_manifest(run_id, model_id, data, **overrides)
        )
        assert response.status_code == 422, response.text
        assert response.json()["detail"]["code"] == code
    other_run = result_manifest(uuid.uuid4(), model_id, data)
    assert harness.complete(run_id, lease, result_manifest=other_run).status_code == 422
    harness.upload(run_id, lease, b"not parquet", name="notes.parquet")
    not_parquet = harness.complete(
        run_id,
        lease,
        result_manifest=result_manifest(
            run_id,
            model_id,
            b"not parquet",
            filename="notes.parquet",
        ),
    )
    assert not_parquet.status_code == 422
    assert not_parquet.json()["detail"]["code"] == "output_invalid"
    assert harness.complete(run_id, lease, status="succeeded").status_code == 422
    assert _run(harness.session, run_id).status == "provisioning"


def test_uploads_are_bounded_and_named(
    harness: RunnerHarness, monkeypatch: pytest.MonkeyPatch
) -> None:
    run_id, claim = _staged_and_claimed(harness)
    lease = claim["lease_token"]

    assert harness.upload(run_id, lease, b"x", name="result-manifest.json").status_code == 422
    assert harness.upload(run_id, lease, b"x", name="Bad Name").status_code in {404, 422}
    assert harness.upload(run_id, "f" * 32, b"x").status_code == 409
    monkeypatch.setattr("backend.config.settings.model_runner_max_output_bytes", 4)
    too_large = harness.upload(run_id, lease, b"12345")
    assert too_large.status_code == 413
    assert too_large.json()["detail"]["code"] == "output_too_large"


def test_runner_routes_take_only_a_runner_token(harness: RunnerHarness) -> None:
    assert harness.call("POST", "/claim", token="lmr_" + "0" * 48, json={}).status_code == 401
    saved = harness.client.headers.pop("Authorization")
    try:
        no_token = harness.client.post(
            "/api/model-runners/claim", json={"labels": ["gpu-5090"], "runner_version": "1"}
        )
    finally:
        harness.client.headers["Authorization"] = saved
    assert no_token.status_code == 401
    user_session = harness.client.post(
        "/api/model-runners/claim", json={"labels": ["gpu-5090"], "runner_version": "1"}
    )
    assert user_session.status_code == 401
    branch = harness.call(
        "POST",
        "/claim",
        json={"labels": ["gpu-5090"], "runner_version": "1"},
        headers={"X-Lodge-Branch-Id": str(uuid.uuid4())},
    )
    # A runner token is not a branch credential, so the header neither selects a
    # branch nor reveals whether one exists: the answer is the ordinary empty claim.
    assert branch.status_code == 204
    assert harness.claim().status_code == 204
    runner = harness.session.get(ModelComputeRunner, harness.runner.id)
    assert runner is not None and runner.last_seen_at is not None
    assert runner.last_seen_version == "1.0.0"
    runner.enabled = False
    runner.disabled_at = runner.last_seen_at
    harness.session.add(runner)
    harness.session.commit()
    assert harness.claim().status_code == 401


def test_completion_during_an_upload_cannot_replace_the_accepted_output(
    harness: RunnerHarness,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.api.modeling import runner_routes
    from backend.modules.modeling.runner_contracts import RunnerCompletion
    from backend.modules.modeling.runner_protocol import complete_run
    from backend.modules.modeling.self_hosted_staging import run_output_key
    from backend.modules.object_storage import get_object_storage, project_storage_scope

    run_id, claim = _staged_and_claimed(harness)
    lease = claim["lease_token"]
    original = predictions_parquet()
    assert harness.upload(run_id, lease, original).status_code == 200
    manifest = result_manifest(run_id, harness.world.model["id"], original)
    check_lease = runner_routes.check_output_lease
    checks = 0

    def finish_after_preflight(session, runner, requested_id, token):
        nonlocal checks
        run = check_lease(session, runner, requested_id, token)
        checks += 1
        if checks == 1:
            complete_run(
                session,
                runner,
                run_id,
                RunnerCompletion(
                    lease_token=lease,
                    status="succeeded",
                    result_manifest=manifest,
                ),
            )
        return run

    monkeypatch.setattr(runner_routes, "check_output_lease", finish_after_preflight)
    response = harness.upload(run_id, lease, b"replacement after completion")
    assert response.status_code == 409, response.text
    run = _run(harness.session, run_id)
    with project_storage_scope(run.tenant_id, run.project_id):
        assert get_object_storage().get(run_output_key(run, "predictions.parquet")) == original
