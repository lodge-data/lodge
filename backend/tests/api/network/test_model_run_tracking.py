"""Per-step metrics, run comparison, and the datasets and outputs of a model.

Runs are driven through the real self-hosted protocol; datasets and outputs are
ordinary Lodge tables that the model workspace only names and links.
"""

from __future__ import annotations

import uuid

import pandas as pd
import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.models.access.users import User
from backend.models.modeling.tracking import ModelRunMetric
from backend.models.projects.projects import Project
from backend.modules.modeling import tracking as tracking_module
from backend.tests.api.admin.duckdb_query_layer_test_helpers import ingest
from backend.tests.support.model_runner_fixtures import (
    RunnerHarness,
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


def _claimed(harness: RunnerHarness) -> tuple[uuid.UUID, str]:
    run_id = harness.admit()
    harness.step()
    claim = harness.claim()
    assert claim.status_code == 200, claim.text
    return run_id, claim.json()["lease_token"]


def _points(*rows: tuple[str, int, float]) -> list[dict]:
    return [{"name": name, "step": step, "value": value} for name, step, value in rows]


def _runner_metrics(harness: RunnerHarness, run_id: uuid.UUID, lease: str, points: list[dict]):
    return harness.call(
        "POST", f"/runs/{run_id}/metrics", json={"lease_token": lease, "points": points}
    )


def _tracking(harness: RunnerHarness, *run_ids: uuid.UUID):
    query = "&".join(f"run_ids={run_id}" for run_id in run_ids)
    return harness.client.get(f"/api/models/{harness.world.model['id']}/run-tracking?{query}")


def test_a_runner_logs_per_step_metrics_and_a_retry_replaces_values(
    harness: RunnerHarness,
) -> None:
    run_id, lease = _claimed(harness)
    first = _runner_metrics(
        harness,
        run_id,
        lease,
        _points(("loss", 0, 0.9), ("loss", 1, 0.6), ("accuracy", 1, 0.5), ("loss", 1, 0.55)),
    )
    assert first.status_code == 200, first.text
    assert first.json() == {"accepted": 3}  # the repeated (loss, 1) keeps the last value
    retry = _runner_metrics(harness, run_id, lease, _points(("loss", 1, 0.5), ("loss", 2, 0.4)))
    assert retry.json() == {"accepted": 2}

    tracked = _tracking(harness, run_id)
    assert tracked.status_code == 200, tracked.text
    (entry,) = tracked.json()["runs"]
    assert entry["run"]["id"] == str(run_id)
    assert entry["parameters"] == {"confidence_floor": "strict"}
    series = {
        item["name"]: [(p["step"], p["value"]) for p in item["points"]] for item in entry["series"]
    }
    assert series == {
        "accuracy": [(1, 0.5)],
        "loss": [(0, 0.9), (1, 0.5), (2, 0.4)],
    }


def test_metrics_need_the_lease_and_a_live_run(harness: RunnerHarness) -> None:
    run_id, lease = _claimed(harness)
    assert (
        _runner_metrics(harness, run_id, "wrong-lease", _points(("loss", 0, 1.0))).status_code
        == 409
    )
    bad_name = _runner_metrics(harness, run_id, lease, _points(("bad name", 0, 1.0)))
    assert bad_name.status_code == 422
    not_finite = harness.call(
        "POST",
        f"/runs/{run_id}/metrics",
        content=(
            f'{{"lease_token": "{lease}", "points": [{{"name": "loss", "step": 0, "value": NaN}}]}}'
        ),
        headers={"Content-Type": "application/json"},
    )
    assert not_finite.status_code == 422
    assert not_finite.json()["detail"]["code"] == "metric_not_finite"

    data = predictions_parquet()
    assert harness.upload(run_id, lease, data).status_code == 200
    manifest = result_manifest(run_id, harness.world.model["id"], data)
    assert harness.complete(run_id, lease, result_manifest=manifest).status_code == 200
    harness.settle()
    late = _runner_metrics(harness, run_id, lease, _points(("loss", 0, 1.0)))
    assert late.status_code == 409
    user_late = harness.client.post(
        f"/api/model-runs/{run_id}/metrics", json={"points": _points(("loss", 0, 1.0))}
    )
    assert user_late.status_code == 409
    assert user_late.json()["detail"]["code"] == "run_finished"


def test_a_run_holds_a_bounded_number_of_points(
    harness: RunnerHarness, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(tracking_module, "MAX_POINTS_PER_RUN", 3)
    run_id, lease = _claimed(harness)
    assert (
        _runner_metrics(
            harness, run_id, lease, _points(("a", 0, 1), ("a", 1, 1), ("a", 2, 1))
        ).status_code
        == 200
    )
    over = _runner_metrics(harness, run_id, lease, _points(("a", 3, 1)))
    assert over.status_code == 422
    assert over.json()["detail"]["code"] == "metric_limit"
    harness.session.expire_all()
    stored = harness.session.exec(
        select(ModelRunMetric).where(ModelRunMetric.run_id == run_id)
    ).all()
    assert len(stored) == 3  # the refused batch left nothing behind


def test_a_user_logs_metrics_to_a_live_run_and_compares_runs(harness: RunnerHarness) -> None:
    run_a, lease_a = _claimed(harness)
    run_b = harness.admit(parameters={"confidence_floor": "loose"})
    posted = harness.client.post(
        f"/api/model-runs/{run_a}/metrics",
        json={"points": _points(("loss", 0, 1.0), ("loss", 1, 0.5))},
    )
    assert posted.status_code == 200, posted.text
    queued = harness.client.post(
        f"/api/model-runs/{run_b}/metrics", json={"points": _points(("loss", 0, 2.0))}
    )
    assert queued.status_code == 200, queued.text

    both = _tracking(harness, run_a, run_b)
    assert both.status_code == 200, both.text
    runs = both.json()["runs"]
    assert [entry["run"]["id"] for entry in runs] == [str(run_a), str(run_b)]
    assert runs[1]["parameters"] == {"confidence_floor": "loose"}
    assert [p["value"] for p in runs[0]["series"][0]["points"]] == [1.0, 0.5]
    assert lease_a

    missing = _tracking(harness, run_a, uuid.uuid4())
    assert missing.status_code == 404


def test_datasets_and_outputs_are_ordinary_tables_linked_to_runs(
    harness: RunnerHarness, db_session: Session, project: Project
) -> None:
    model_id = harness.world.model["id"]
    run_id, lease = _claimed(harness)
    data = predictions_parquet()
    assert harness.upload(run_id, lease, data).status_code == 200
    manifest = result_manifest(run_id, model_id, data)
    assert harness.complete(run_id, lease, result_manifest=manifest).status_code == 200
    harness.settle()

    listed = harness.client.get(f"/api/models/{model_id}/datasets")
    assert listed.status_code == 200, listed.text
    body = listed.json()
    (context,) = body["datasets"]
    assert context["table_id"] == str(harness.world.context.id)
    assert context["declared"] == []
    (use,) = context["uses"]
    assert (use["run_id"], use["role"], use["run_kind"]) == (
        str(run_id),
        "context",
        "batch_predict",
    )
    assert use["transaction_id"] == str(harness.world.context.live_transaction_id)
    (output,) = body["outputs"]
    assert output["run_id"] == str(run_id)
    assert output["model_version_id"] == harness.world.version["id"]
    assert output["row_count"] == 3

    holdout = ingest(
        db_session, project, pd.DataFrame({"a": [1, 2, 3, 4]}), f"holdout_{uuid.uuid4().hex[:6]}"
    )
    linked = harness.client.post(
        f"/api/models/{model_id}/datasets", json={"table_id": str(holdout.id), "role": "evaluation"}
    )
    assert linked.status_code == 201, linked.text
    again = harness.client.post(
        f"/api/models/{model_id}/datasets", json={"table_id": str(holdout.id), "role": "evaluation"}
    )
    assert again.json()["id"] == linked.json()["id"]
    after = harness.client.get(f"/api/models/{model_id}/datasets").json()
    declared = next(item for item in after["datasets"] if item["table_id"] == str(holdout.id))
    assert [link["role"] for link in declared["declared"]] == ["evaluation"]
    assert declared["row_count"] == 4 and declared["uses"] == []

    refused = harness.client.post(
        f"/api/models/{model_id}/datasets", json={"table_id": str(uuid.uuid4()), "role": "train"}
    )
    assert refused.status_code == 404
    bad_role = harness.client.post(
        f"/api/models/{model_id}/datasets", json={"table_id": str(holdout.id), "role": "prediction"}
    )
    assert bad_role.status_code == 422

    removed = harness.client.delete(f"/api/models/{model_id}/datasets/{linked.json()['id']}")
    assert removed.status_code == 204
    final = harness.client.get(f"/api/models/{model_id}/datasets").json()
    assert all(item["table_id"] != str(holdout.id) for item in final["datasets"])
    db_session.expire_all()
    assert db_session.get(type(holdout), holdout.id) is not None  # the table itself stays
