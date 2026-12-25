"""A self-hosted runner evaluates and trains uploaded models, and that evidence approves them.

Evaluation reports metrics that approval checks against the release policy. Training uploads a
new bundle in parts that Lodge registers as the model's next candidate version. Running code that
nobody approved needs the release capability, and a run's console output is readable afterwards.
"""

from __future__ import annotations

import hashlib
import io
import json
import random
import tarfile
import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.modeling.lifecycle import ModelAsset, ModelRun, ModelVersion
from backend.models.projects.members import ProjectMember
from backend.models.projects.projects import Project
from backend.models.video import VideoAsset
from backend.modules.modeling.runner_manifest import RUN_OUTPUTS
from backend.modules.permissions.role_lookup import role_id_for_key
from backend.tests.conftest import _token_for
from backend.tests.support.model_runner_fixtures import (
    MANIFEST,
    VIDEO_BYTES,
    RunnerHarness,
    bundle_bytes,
    register,
    upload_file,
    video_world,
)

pytestmark = pytest.mark.integration

DEV_MANIFEST: dict[str, Any] = {
    **MANIFEST,
    "entrypoints": {"evaluate": ["python", "evaluate.py"], "train": ["python", "train.py"]},
    "inputs": {
        "prediction": "video",
        "evaluation": "video",
        "train": "video",
        "context": "datatable",
    },
    "outputs": {"predictions": {"format": "parquet"}, "metrics": {"format": "json"}},
}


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


def _candidate(harness: RunnerHarness, project: Project, *, extra: bytes = b"v2") -> dict:
    """A newly uploaded version that declares evaluate and train, not yet approved."""

    file_id = upload_file(
        harness.client,
        project,
        f"dev-{uuid.uuid4().hex[:6]}.tar.gz",
        bundle_bytes(manifest=DEV_MANIFEST, extra=extra),
        "application/gzip",
    )
    response = register(harness.client, harness.world.model["id"], file_id)
    assert response.status_code == 201, response.text
    return response.json()


def _second_video(harness: RunnerHarness, project: Project, actor: User) -> VideoAsset:
    file_id = upload_file(harness.client, project, "game2.mp4", VIDEO_BYTES + b"2", "video/mp4")
    video = VideoAsset(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Game 2",
        source_file_id=uuid.UUID(file_id),
        content_type="video/mp4",
        size_bytes=len(VIDEO_BYTES) + 1,
        duration_seconds=3600.0,
        created_by=actor.id,
    )
    harness.session.add(video)
    harness.session.commit()
    harness.session.refresh(video)
    return video


def _video_input(role: str, video: VideoAsset) -> dict[str, str]:
    return {"role": role, "kind": "video", "video_id": str(video.id)}


def _run(session: Session, run_id: uuid.UUID) -> ModelRun:
    session.expire_all()
    run = session.get(ModelRun, run_id)
    assert run is not None
    return run


def _evaluation_body(version: dict, video: VideoAsset, **overrides: Any) -> dict[str, Any]:
    return {
        "run_kind": "evaluate",
        "source_model_version_id": version["id"],
        "inputs": [_video_input("evaluation", video)],
        **overrides,
    }


def _claim(harness: RunnerHarness, run_id: uuid.UUID) -> dict:
    harness.step()
    claimed = harness.claim()
    assert claimed.status_code == 200, claimed.text
    assert claimed.json()["run_id"] == str(run_id)
    return claimed.json()


def _complete_evaluation(
    harness: RunnerHarness, run_id: uuid.UUID, lease: str, metrics: dict[str, Any]
) -> None:
    harness.heartbeat(run_id, lease, message="scoring", percent=50)
    done = harness.complete(
        run_id,
        lease,
        result_manifest={
            "schema_version": 1,
            "status": "succeeded",
            "run_id": str(run_id),
            "model_id": harness.world.model["id"],
            "run_kind": "evaluate",
            "metrics": metrics,
        },
    )
    assert done.status_code == 200, done.text
    harness.settle()


def _set_policy(session: Session, model_id: str, policy: dict[str, Any]) -> None:
    model = session.get(ModelAsset, uuid.UUID(model_id))
    assert model is not None
    model.release_policy = policy
    session.add(model)
    session.commit()


def test_candidate_evaluation_on_a_runner_approves_an_uploaded_version(
    harness: RunnerHarness, project: Project
) -> None:
    candidate = _candidate(harness, project)
    run_id = harness.admit(**_evaluation_body(candidate, harness.world.video))
    claim = _claim(harness, run_id)
    manifest = claim["manifest"]
    assert manifest["run_kind"] == "evaluate"
    assert manifest["outputs"] == RUN_OUTPUTS["evaluate"]
    assert [item["role"] for item in manifest["inputs"]] == ["evaluation"]
    assert manifest["source_overlay"] is None
    assert manifest["model_version"]["artifact_sha256"] == candidate["artifact_sha256"]

    _complete_evaluation(harness, run_id, claim["lease_token"], {"recall": 0.91, "events": 40})

    run = _run(harness.session, run_id)
    assert run.status == "succeeded", run.terminal_error_message
    assert run.result_manifest_sha256 is not None
    assert run.output_datatable_id is None
    tracked = harness.client.get(
        f"/api/models/{harness.world.model['id']}/run-tracking?run_ids={run_id}"
    )
    assert tracked.status_code == 200, tracked.text
    assert tracked.json()["runs"][0]["summary_metrics"] == {"recall": 0.91, "events": 40}
    assert tracked.json()["runs"][0]["run"]["input_bindings"][0]["role"] == "evaluation"
    approve = f"/api/models/{harness.world.model['id']}/versions/{candidate['id']}/approve"
    _set_policy(
        harness.session,
        harness.world.model["id"],
        {"metric_thresholds": {"recall": {"min": 0.95}}},
    )
    refused = harness.client.post(approve, json={"evaluation_run_id": str(run_id)})
    assert refused.status_code == 409
    assert refused.json()["detail"]["code"] == "release_policy_failed"

    _set_policy(
        harness.session,
        harness.world.model["id"],
        {"metric_thresholds": {"recall": {"min": 0.9}}},
    )
    approved = harness.client.post(approve, json={"evaluation_run_id": str(run_id)})
    assert approved.status_code == 200, approved.text
    body = approved.json()
    assert body["state"] == "approved"
    assert body["approval_evaluation_run_id"] == str(run_id)
    assert str(run_id) in body["approval_note"]


def test_an_evaluation_of_another_version_does_not_approve_this_one(
    harness: RunnerHarness, project: Project
) -> None:
    evaluated = _candidate(harness, project)
    other = _candidate(harness, project, extra=b"v3")
    run_id = harness.admit(**_evaluation_body(evaluated, harness.world.video))
    claim = _claim(harness, run_id)
    _complete_evaluation(harness, run_id, claim["lease_token"], {"recall": 1.0})

    response = harness.client.post(
        f"/api/models/{harness.world.model['id']}/versions/{other['id']}/approve",
        json={"evaluation_run_id": str(run_id)},
    )

    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "independent_evaluation_required"


def test_a_version_must_offer_the_run_kind_it_is_asked_for(
    harness: RunnerHarness, project: Project
) -> None:
    predict_only = harness.world.version
    response = harness.client.post(
        f"/api/models/{harness.world.model['id']}/runs",
        json={
            **harness.world.run_body(),
            **_evaluation_body(predict_only, harness.world.video),
        },
    )

    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "run_kind_unsupported"


def test_evaluation_inputs_are_checked_against_the_bundle(
    harness: RunnerHarness, project: Project
) -> None:
    candidate = _candidate(harness, project)
    response = harness.client.post(
        f"/api/models/{harness.world.model['id']}/runs",
        json={
            **harness.world.run_body(),
            **_evaluation_body(
                candidate,
                harness.world.video,
                inputs=[
                    {
                        "role": "evaluation",
                        "table_id": str(harness.world.context.id),
                        "transaction_id": str(harness.world.context.live_transaction_id),
                    }
                ],
            ),
        },
    )

    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "input_kind_mismatch"


def test_unapproved_code_runs_only_for_someone_who_can_release(
    harness: RunnerHarness,
    project: Project,
    normal_user: User,
    admin_client: TestClient,
    db_session: Session,
) -> None:
    candidate = _candidate(harness, project)
    db_session.add(
        ProjectMember(
            project_id=project.id,
            user_id=normal_user.id,
            role_id=role_id_for_key(db_session, key="editor", tenant_id=None),
        )
    )
    db_session.commit()
    admin_client.headers["Authorization"] = f"Bearer {_token_for(normal_user)}"

    response = admin_client.post(
        f"/api/models/{harness.world.model['id']}/runs",
        json={**harness.world.run_body(), **_evaluation_body(candidate, harness.world.video)},
    )

    assert response.status_code in {403, 404}, response.text


def _tar(files: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
    return buffer.getvalue()


def _trained_bundle() -> bytes:
    return _TRAINED


_TRAINED = _tar(
    {
        "lodge-model.json": json.dumps(DEV_MANIFEST).encode(),
        "MODEL_CARD.md": b"# Possessions trained\n\nTrained on a labelled game.\n",
        "possessions/__main__.py": b"print('trained')\n",
        # Incompressible, so the archive spans several upload parts.
        "weights.bin": random.Random(7).randbytes(6000),
    }
)


def _upload_parts(
    harness: RunnerHarness, run_id: uuid.UUID, lease: str, data: bytes, size: int
) -> list[dict[str, Any]]:
    parts = []
    for index in range(0, len(data), size):
        chunk = data[index : index + size]
        name = f"model-bundle.tar.gz.part{index // size:04d}"
        assert harness.upload(run_id, lease, chunk, name=name).status_code == 200
        parts.append(
            {
                "filename": name,
                "sha256": hashlib.sha256(chunk).hexdigest(),
                "size_bytes": len(chunk),
            }
        )
    return parts


def _training_result(
    harness: RunnerHarness,
    run_id: uuid.UUID,
    data: bytes,
    parts: list[dict[str, Any]],
    **extra: Any,
) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "status": "succeeded",
        "run_id": str(run_id),
        "model_id": harness.world.model["id"],
        "run_kind": "train",
        "bundle": {
            "filename": "model-bundle.tar.gz",
            "sha256": hashlib.sha256(data).hexdigest(),
            "size_bytes": len(data),
            "parts": parts,
        },
        **extra,
    }


def _train(harness: RunnerHarness, project: Project) -> tuple[dict, uuid.UUID]:
    base = _candidate(harness, project)
    run_id = harness.admit(
        run_kind="train",
        source_model_version_id=base["id"],
        inputs=[_video_input("train", harness.world.video)],
    )
    claim = _claim(harness, run_id)
    assert claim["manifest"]["outputs"] == RUN_OUTPUTS["train"]
    lease = claim["lease_token"]
    data = _trained_bundle()
    parts = _upload_parts(harness, run_id, lease, data, 1500)
    assert len(parts) > 1
    harness.heartbeat(run_id, lease, message="saving weights", percent=90)
    done = harness.complete(
        run_id,
        lease,
        result_manifest=_training_result(harness, run_id, data, parts, metrics={"loss": 0.12}),
    )
    assert done.status_code == 200, done.text
    harness.settle()
    return base, run_id


def test_training_on_a_runner_registers_the_bundle_as_a_new_candidate(
    harness: RunnerHarness, project: Project
) -> None:
    base, run_id = _train(harness, project)

    run = _run(harness.session, run_id)
    assert run.status == "succeeded", run.terminal_error_message
    assert run.output_model_version_id is not None
    version = harness.session.get(ModelVersion, run.output_model_version_id)
    assert version is not None
    assert version.version == 3
    assert version.state == "candidate"
    assert version.source_kind == "training_run"
    assert version.training_run_id == run_id
    assert version.metrics_summary == {"loss": 0.12}
    assert version.artifact_sha256 == hashlib.sha256(_trained_bundle()).hexdigest()
    assert version.input_schema["run_kinds"] == ["batch_predict", "evaluate", "train"]
    assert version.training_summary["bundle"]["training_run_id"] == str(run_id)
    cards = harness.client.get(f"/api/models/{harness.world.model['id']}/versions").json()
    assert {row["id"] for row in cards} >= {base["id"], str(version.id)}


def test_a_trained_version_is_approved_only_on_an_independent_evaluation(
    harness: RunnerHarness, project: Project, admin_user: User
) -> None:
    _base, train_id = _train(harness, project)
    trained = harness.session.get(
        ModelVersion, _run(harness.session, train_id).output_model_version_id
    )
    assert trained is not None
    approve = f"/api/models/{harness.world.model['id']}/versions/{trained.id}/approve"
    version = {"id": str(trained.id)}

    same_data = harness.admit(**_evaluation_body(version, harness.world.video))
    claim = _claim(harness, same_data)
    _complete_evaluation(harness, same_data, claim["lease_token"], {"recall": 0.99})
    leaked = harness.client.post(approve, json={"evaluation_run_id": str(same_data)})
    assert leaked.status_code == 409
    assert leaked.json()["detail"]["code"] == "evaluation_data_not_independent"

    fresh = _second_video(harness, project, admin_user)
    independent = harness.admit(**_evaluation_body(version, fresh))
    claim = _claim(harness, independent)
    _complete_evaluation(harness, independent, claim["lease_token"], {"recall": 0.9})
    approved = harness.client.post(approve, json={"evaluation_run_id": str(independent)})
    assert approved.status_code == 200, approved.text
    assert approved.json()["approval_evaluation_run_id"] == str(independent)


def test_a_trained_bundle_that_is_not_a_valid_bundle_fails_the_run(
    harness: RunnerHarness, project: Project
) -> None:
    base = _candidate(harness, project)
    run_id = harness.admit(
        run_kind="train",
        source_model_version_id=base["id"],
        inputs=[_video_input("train", harness.world.video)],
    )
    lease = _claim(harness, run_id)["lease_token"]
    data = _tar({"weights.bin": b"no manifest here"})
    parts = _upload_parts(harness, run_id, lease, data, 10_000)
    harness.complete(run_id, lease, result_manifest=_training_result(harness, run_id, data, parts))
    harness.settle()

    run = _run(harness.session, run_id)
    assert run.status == "failed"
    assert run.terminal_error_code == "model_finalization_failed"
    assert "lodge-model.json" in (run.terminal_error_message or "")
    assert run.output_model_version_id is None


def test_a_training_result_must_match_its_uploaded_parts(
    harness: RunnerHarness, project: Project
) -> None:
    base = _candidate(harness, project)
    run_id = harness.admit(
        run_kind="train",
        source_model_version_id=base["id"],
        inputs=[_video_input("train", harness.world.video)],
    )
    lease = _claim(harness, run_id)["lease_token"]
    data = _trained_bundle()
    parts = _upload_parts(harness, run_id, lease, data, 1500)
    parts[0] = {**parts[0], "sha256": "e" * 64}

    response = harness.complete(
        run_id, lease, result_manifest=_training_result(harness, run_id, data, parts)
    )

    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "output_mismatch"


def test_a_run_log_is_readable_after_the_run(harness: RunnerHarness, project: Project) -> None:
    candidate = _candidate(harness, project)
    run_id = harness.admit(**_evaluation_body(candidate, harness.world.video))
    claim = _claim(harness, run_id)
    lease = claim["lease_token"]

    assert harness.client.get(f"/api/model-runs/{run_id}/log").status_code == 404
    log = b"loading weights\nscored 40 events\n"
    assert harness.upload(run_id, lease, log, name="run.log").status_code == 200
    harness.complete(run_id, lease, status="failed", error_message="entrypoint exited with code 1")
    harness.settle()

    response = harness.client.get(f"/api/model-runs/{run_id}/log")
    assert response.status_code == 200
    assert response.text == log.decode()
    assert response.headers["content-type"].startswith("text/plain")
    run = _run(harness.session, run_id)
    assert run.status == "failed" and run.terminal_error_code == "runner_failed"
