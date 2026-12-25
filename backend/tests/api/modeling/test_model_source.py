"""A video events model is developed from editable source: files, versions built from them,
and runs of the draft laid over its base version."""

from __future__ import annotations

import io
import json
import tarfile
import uuid
import zipfile
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.modeling.lifecycle import ModelAsset, ModelRun, ModelVersion
from backend.models.projects.members import ProjectMember
from backend.models.projects.projects import Project
from backend.modules.modeling.source_template import FILES as TEMPLATE
from backend.modules.object_storage import get_object_storage, project_storage_scope
from backend.modules.permissions.role_lookup import role_id_for_key
from backend.tests.conftest import _token_for
from backend.tests.support.model_bundle_jobs import BundleJobOutcome, finish_bundle_request
from backend.tests.support.model_runner_fixtures import (
    RunnerHarness,
    create_video_model,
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


def _source(client: TestClient, model_id: str) -> dict[str, Any]:
    response = client.get(f"/api/models/{model_id}/source")
    assert response.status_code == 200, response.text
    return response.json()


def _start(client: TestClient, model_id: str, revision: int, **body: Any) -> BundleJobOutcome:
    response = client.post(
        f"/api/models/{model_id}/source/start", json={"expected_revision": revision, **body}
    )
    return finish_bundle_request(
        client, response, success_status=200, result=lambda _job: _source(client, model_id)
    )


def _put(client: TestClient, model_id: str, path: str, content: str, revision: int):
    return client.put(
        f"/api/models/{model_id}/source/files/{path}",
        json={"content": content, "expected_revision": revision},
    )


def _build(client: TestClient, model_id: str, revision: int) -> BundleJobOutcome:
    response = client.post(
        f"/api/models/{model_id}/source/build", json={"expected_revision": revision}
    )
    return finish_bundle_request(
        client, response, success_status=201, result=lambda job: job["model_version"]
    )


def test_a_model_without_source_reads_as_empty(admin_client: TestClient, project: Project) -> None:
    model = create_video_model(admin_client, project)

    assert _source(admin_client, model["id"]) == {
        "revision": 0,
        "base_version_id": None,
        "files": {},
        "locked_entries": [],
    }


def test_the_template_starts_a_draft_whose_files_can_be_edited(
    admin_client: TestClient, project: Project
) -> None:
    model = create_video_model(admin_client, project)

    started = _start(admin_client, model["id"], 0, template=True)
    assert started.status_code == 200, started.text
    assert started.json()["revision"] == 1
    assert set(started.json()["files"]) == set(TEMPLATE)

    edited = _put(admin_client, model["id"], "notes/readme.md", "# Notes\n", 1)
    assert edited.status_code == 200
    assert edited.json()["revision"] == 2
    assert edited.json()["files"]["notes/readme.md"] == "# Notes\n"

    stale = _put(admin_client, model["id"], "notes/readme.md", "again", 1)
    assert stale.status_code == 409
    assert stale.json()["detail"]["code"] == "source_revision_conflict"

    removed = admin_client.delete(
        f"/api/models/{model['id']}/source/files/notes/readme.md?expected_revision=2"
    )
    assert removed.status_code == 200 and "notes/readme.md" not in removed.json()["files"]
    assert removed.json()["revision"] == 3
    missing = admin_client.delete(
        f"/api/models/{model['id']}/source/files/notes/readme.md?expected_revision=3"
    )
    assert missing.status_code == 404


@pytest.mark.parametrize(
    ("path", "content", "status", "code"),
    [
        ("%2E%2E/escape.py", "x", 422, "source_path_invalid"),
        ("a b.py", "x", 422, "source_path_invalid"),
        ("a//b.py", "x", 422, "source_path_invalid"),
        ("a.py", "bin\x00ary", 422, "source_content_invalid"),
        ("big.py", "x" * (1024 * 1024 + 1), 413, "source_file_too_large"),
    ],
)
def test_unsafe_paths_and_content_are_refused(
    admin_client: TestClient, project: Project, path: str, content: str, status: int, code: str
) -> None:
    model = create_video_model(admin_client, project)
    _start(admin_client, model["id"], 0, template=True)

    response = _put(admin_client, model["id"], path, content, 1)

    assert response.status_code == status, response.text
    assert response.json()["detail"]["code"] == code
    assert _source(admin_client, model["id"])["revision"] == 1


def test_writing_before_starting_is_refused(admin_client: TestClient, project: Project) -> None:
    model = create_video_model(admin_client, project)

    response = _put(admin_client, model["id"], "a.py", "x", 0)

    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "source_not_started"


def test_start_needs_exactly_one_origin(admin_client: TestClient, project: Project) -> None:
    model = create_video_model(admin_client, project)

    assert _start(admin_client, model["id"], 0).status_code == 422
    assert (
        _start(
            admin_client, model["id"], 0, template=True, version_id=str(uuid.uuid4())
        ).status_code
        == 422
    )


def test_a_draft_starts_from_a_versions_bundle_and_builds_the_next_version(
    harness: RunnerHarness,
) -> None:
    client, model_id = harness.client, harness.world.model["id"]
    base = harness.world.version

    started = _start(client, model_id, 0, version_id=base["id"])
    assert started.status_code == 200, started.text
    draft = started.json()
    assert draft["base_version_id"] == base["id"]
    assert set(draft["files"]) == {"lodge-model.json", "MODEL_CARD.md", "possessions/__main__.py"}
    assert draft["files"]["possessions/__main__.py"] == "print('hello')\n"

    edited = _put(client, model_id, "possessions/__main__.py", "print('edited')\n", 1)
    built = _build(client, model_id, 2)
    assert edited.status_code == 200 and built.status_code == 201, built.text
    version = built.json()
    assert version["version"] == 2 and version["state"] == "candidate"
    assert version["source_kind"] == "uploaded_artifact"
    stored = harness.session.get(ModelVersion, uuid.UUID(version["id"]))
    assert stored is not None
    assert stored.training_summary["bundle"]["source"] == "editor"
    assert stored.training_summary["bundle"]["source_revision"] == 2
    assert stored.training_summary["bundle"]["base_version_id"] == base["id"]
    with project_storage_scope(stored.tenant_id, stored.project_id):
        archive = get_object_storage().get(stored.artifact_key)
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as tar:
        names = tar.getnames()
        assert sorted(names) == ["MODEL_CARD.md", "lodge-model.json", "possessions/__main__.py"]
        member = tar.extractfile("possessions/__main__.py")
        assert member is not None and member.read() == b"print('edited')\n"

    after = _source(client, model_id)
    assert after["revision"] == 3
    assert after["base_version_id"] == version["id"]
    again = _build(client, model_id, 2)
    assert again.status_code == 409
    assert again.json()["detail"]["code"] == "source_revision_conflict"


def test_a_template_draft_builds_a_zip_bundle_that_declares_evaluation(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    model = create_video_model(admin_client, project)
    _start(admin_client, model["id"], 0, template=True)

    built = _build(admin_client, model["id"], 1)

    assert built.status_code == 201, built.text
    version = built.json()
    assert version["input_schema"]["run_kinds"] == ["batch_predict", "evaluate"]
    stored = db_session.get(ModelVersion, uuid.UUID(version["id"]))
    assert stored is not None and stored.training_summary["bundle"]["format"] == "zip"
    with project_storage_scope(stored.tenant_id, stored.project_id):
        archive = get_object_storage().get(stored.artifact_key)
    assert set(zipfile.ZipFile(io.BytesIO(archive)).namelist()) == set(TEMPLATE)
    card = admin_client.get(f"/api/models/{model['id']}/versions").json()
    assert card[0]["id"] == version["id"]


def test_a_draft_that_is_not_a_valid_bundle_is_refused_with_the_reason(
    admin_client: TestClient, project: Project
) -> None:
    model = create_video_model(admin_client, project)
    _start(admin_client, model["id"], 0, template=True)
    _put(admin_client, model["id"], "lodge-model.json", '{"schema_version": 1}', 1)

    response = _build(admin_client, model["id"], 2)

    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "bundle_invalid"
    assert "lodge-model.json is invalid" in response.json()["detail"]["message"]


def test_source_is_for_video_events_models_only(
    admin_client: TestClient, db_session: Session, project: Project, admin_user: User
) -> None:
    model = ModelAsset(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="tabular",
        task_type="classification",
        target_column="label",
        input_schema={"columns": []},
        output_schema={"columns": []},
        training_spec={},
        release_policy={},
        created_by=admin_user.id,
        updated_by=admin_user.id,
    )
    db_session.add(model)
    db_session.commit()

    response = _start(admin_client, str(model.id), 0, template=True)

    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "source_unsupported"


def _draft_over_template_version(harness: RunnerHarness) -> tuple[dict, int]:
    client, model_id = harness.client, harness.world.model["id"]
    _start(client, model_id, _source(client, model_id)["revision"], template=True)
    revision = _source(client, model_id)["revision"]
    version = _build(client, model_id, revision).json()
    started = _start(client, model_id, revision + 1, version_id=version["id"])
    assert started.status_code == 200, started.text
    return version, started.json()["revision"]


def _draft_run(harness: RunnerHarness, version: dict, revision: int, **overrides: Any) -> dict:
    return {
        "run_kind": "evaluate",
        "source_model_version_id": version["id"],
        "source_draft_revision": revision,
        "inputs": [
            {"role": "evaluation", "kind": "video", "video_id": str(harness.world.video.id)}
        ],
        **overrides,
    }


def test_a_draft_run_lays_the_current_source_over_its_base_version(
    harness: RunnerHarness,
) -> None:
    client, model_id = harness.client, harness.world.model["id"]
    version, revision = _draft_over_template_version(harness)
    edited = _put(client, model_id, "predict.py", "print('draft edit')\n", revision)
    revision = edited.json()["revision"]

    run_id = harness.admit(**_draft_run(harness, version, revision))
    harness.step()
    claimed = harness.claim()
    assert claimed.status_code == 200, claimed.text
    overlay = claimed.json()["manifest"]["source_overlay"]
    assert overlay["url"].startswith("/api/objects/")
    document = harness.anonymous_get(overlay["url"])
    assert document.status_code == 200
    assert json.loads(document.content)["files"]["predict.py"] == "print('draft edit')\n"
    assert overlay["sha256"] and overlay["size_bytes"] == len(document.content)
    harness.session.expire_all()
    run = harness.session.get(ModelRun, run_id)
    assert run is not None
    assert run.run_spec["source_overlay"]["draft_revision"] == revision
    assert run.source_model_version_id == uuid.UUID(version["id"])

    stale = client.post(
        f"/api/models/{model_id}/runs",
        json={**harness.world.run_body(), **_draft_run(harness, version, revision - 1)},
    )
    assert stale.status_code == 409
    assert stale.json()["detail"]["code"] == "source_revision_stale"


def test_a_draft_run_is_judged_by_the_drafts_own_contract(harness: RunnerHarness) -> None:
    client, model_id = harness.client, harness.world.model["id"]
    version, revision = _draft_over_template_version(harness)
    manifest = json.loads(_source(client, model_id)["files"]["lodge-model.json"])
    manifest["entrypoints"] = {}
    manifest["inputs"].pop("evaluation")
    manifest["outputs"].pop("metrics")
    edited = _put(client, model_id, "lodge-model.json", json.dumps(manifest), revision)

    response = client.post(
        f"/api/models/{model_id}/runs",
        json={
            **harness.world.run_body(),
            **_draft_run(harness, version, edited.json()["revision"]),
        },
    )

    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "run_kind_unsupported"


def test_a_draft_run_must_use_the_version_the_draft_was_started_from(
    harness: RunnerHarness,
) -> None:
    client, model_id = harness.client, harness.world.model["id"]
    _version, revision = _draft_over_template_version(harness)

    response = client.post(
        f"/api/models/{model_id}/runs",
        json={
            **harness.world.run_body(),
            **_draft_run(harness, harness.world.version, revision),
        },
    )

    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "source_base_mismatch"


def test_a_draft_cannot_run_a_batch_prediction(harness: RunnerHarness) -> None:
    version, revision = _draft_over_template_version(harness)

    response = harness.client.post(
        f"/api/models/{harness.world.model['id']}/runs",
        json={**harness.world.run_body(), "source_draft_revision": revision},
    )

    assert response.status_code == 422
    assert "Build the draft into a version" in response.text


def test_reading_source_needs_read_and_editing_needs_train(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    normal_user: User,
) -> None:
    model = create_video_model(admin_client, project)
    db_session.add(
        ProjectMember(
            project_id=project.id,
            user_id=normal_user.id,
            role_id=role_id_for_key(db_session, key="viewer", tenant_id=None),
        )
    )
    db_session.commit()
    admin_client.headers["Authorization"] = f"Bearer {_token_for(normal_user)}"

    assert admin_client.get(f"/api/models/{model['id']}/source").status_code == 200
    assert _start(admin_client, model["id"], 0, template=True).status_code in {403, 404}
    assert _build(admin_client, model["id"], 1).status_code in {403, 404}


def test_an_evaluation_of_draft_source_is_not_evidence_for_the_version_under_it(
    harness: RunnerHarness,
) -> None:
    client, model_id = harness.client, harness.world.model["id"]
    version, revision = _draft_over_template_version(harness)
    run_id = harness.admit(**_draft_run(harness, version, revision))
    harness.step()
    lease = harness.claim().json()["lease_token"]
    harness.heartbeat(run_id, lease, message="scoring", percent=50)
    done = harness.complete(
        run_id,
        lease,
        result_manifest={
            "schema_version": 1,
            "status": "succeeded",
            "run_id": str(run_id),
            "model_id": model_id,
            "run_kind": "evaluate",
            "metrics": {"recall": 0.99},
        },
    )
    assert done.status_code == 200, done.text
    harness.settle()

    run = client.get(f"/api/model-runs/{run_id}").json()
    assert run["status"] == "succeeded"
    assert run["source_draft_revision"] == revision
    assert run["result_summary"] == {"metrics": {"recall": 0.99}}
    refused = client.post(
        f"/api/models/{model_id}/versions/{version['id']}/approve",
        json={"evaluation_run_id": str(run_id)},
    )

    assert refused.status_code == 409
    assert refused.json()["detail"]["code"] == "draft_evaluation_not_evidence"


def test_a_draft_on_a_withheld_base_version_names_its_revision_and_can_start_over(
    harness: RunnerHarness, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, model_id = harness.client, harness.world.model["id"]
    base = harness.world.version
    assert _start(client, model_id, 0, version_id=base["id"]).status_code == 200

    from fastapi import HTTPException

    from backend.modules.modeling import snapshot_access

    original = snapshot_access.require_version

    def withheld(session, version, **kwargs):
        if str(version.id) == base["id"]:
            raise HTTPException(409, {"code": "model_input_identity_unavailable"})
        return original(session, version, **kwargs)

    monkeypatch.setattr(snapshot_access, "require_version", withheld)

    blocked = client.get(f"/api/models/{model_id}/source")
    assert blocked.status_code == 409
    detail = blocked.json()["detail"]
    assert detail["code"] == "model_source_base_unverifiable"
    assert detail["revision"] == 1
    assert "files" not in detail

    restarted = _start(client, model_id, detail["revision"], template=True)
    assert restarted.status_code == 200, restarted.text
    assert restarted.json()["revision"] == 2
    assert restarted.json()["base_version_id"] is None
    assert _source(client, model_id)["revision"] == 2


def test_a_denied_base_version_is_not_offered_a_restart(
    harness: RunnerHarness, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, model_id = harness.client, harness.world.model["id"]
    base = harness.world.version
    assert _start(client, model_id, 0, version_id=base["id"]).status_code == 200

    from fastapi import HTTPException

    from backend.modules.modeling import snapshot_access

    def denied(session, version, **kwargs):
        raise HTTPException(403, {"code": "model_content_unavailable"})

    monkeypatch.setattr(snapshot_access, "require_version", denied)
    refused = client.get(f"/api/models/{model_id}/source")
    assert refused.status_code == 403
    assert refused.json()["detail"]["code"] == "model_content_unavailable"
