"""Evaluations publish governed examples and retain each run's exact output snapshot."""

from __future__ import annotations

import hashlib
import io
import uuid

import pandas as pd
import pytest
from sqlmodel import select

from backend.models.assets.edges import AssetEdge
from backend.models.projects.projects import Project
from backend.tests.api.modeling.test_model_runner_evaluation import (
    _candidate,
    _claim,
    _evaluation_body,
    _run,
)
from backend.tests.api.modeling.test_model_runner_evaluation import (
    harness as harness,
)
from backend.tests.support.model_runner_fixtures import RunnerHarness

pytestmark = pytest.mark.integration


def _report(harness: RunnerHarness, run_id: uuid.UUID, count: int = 3) -> tuple[bytes, dict]:
    frame = pd.DataFrame(
        {
            "example": list(range(count)),
            "prediction": [2] * count,
            "actual count": [1] * count,
            "predicted_events": [[1.25, 2.5]] * count,
            "note": ["Human reviewed"] * count,
            "video": [str(harness.world.video.id)] * count,
            "time": [10.5] * count,
        }
    )
    buffer = io.BytesIO()
    frame.to_parquet(buffer, index=False)
    data = buffer.getvalue()
    return data, {
        "schema_version": 1,
        "status": "succeeded",
        "run_id": str(run_id),
        "model_id": harness.world.model["id"],
        "run_kind": "evaluate",
        "metrics": {"accuracy": 0.0},
        "predictions": {
            "filename": "predictions.parquet",
            "sha256": hashlib.sha256(data).hexdigest(),
            "size_bytes": len(data),
            "row_count": count,
            "columns": list(frame.columns),
        },
        "evaluation": {
            "schema_version": 1,
            "comparisons": [
                {"label": "Count", "prediction": "prediction", "actual": "actual count"}
            ],
            "case_id_column": "example",
            "context_columns": ["note"],
            "media": {"kind": "video", "asset_column": "video", "time_column": "time"},
        },
    }


def test_examples_remain_pinned_after_a_later_evaluation(harness: RunnerHarness, project: Project):
    candidate = _candidate(harness, project)

    def evaluate(count: int):
        run_id = harness.admit(**_evaluation_body(candidate, harness.world.video))
        lease = _claim(harness, run_id)["lease_token"]
        data, result = _report(harness, run_id, count)
        assert harness.upload(run_id, lease, data).status_code == 200
        done = harness.complete(run_id, lease, result_manifest=result)
        assert done.status_code == 200, done.text
        harness.settle()
        run = _run(harness.session, run_id)
        assert run.status == "succeeded", run.terminal_error_message
        return run

    first = evaluate(3)
    summary = dict(first.result_summary["evaluation"])
    second = evaluate(1)
    assert first.output_datatable_id == second.output_datatable_id
    assert summary["transaction_id"] != second.result_summary["evaluation"]["transaction_id"]
    assert summary["row_count"] == 3
    preview = harness.client.get(
        f"/api/tables/{summary['table_id']}/preview",
        params={
            "project_id": str(project.id),
            "as_of_transaction": summary["transaction_id"],
            "offset": 1,
            "limit": 2,
        },
    )
    assert preview.status_code == 200, preview.text
    assert [row["example"] for row in preview.json()["rows"]] == [1, 2]
    assert preview.json()["rows"][0]["note"] == "Human reviewed"
    assert summary["comparisons"][0]["actual"] == "actual_count"
    import json

    assert json.loads(preview.json()["rows"][0]["predicted_events"]) == [1.25, 2.5]
    tracked = harness.client.get(f"/api/models/{harness.world.model['id']}/runs")
    assert tracked.status_code == 200, tracked.text
    saved = next(row for row in tracked.json() if row["id"] == str(first.id))
    assert saved["result_summary"]["evaluation"] == summary
    edges = harness.session.exec(
        select(AssetEdge).where(
            AssetEdge.downstream_id == first.output_datatable_id,
            AssetEdge.upstream_id == harness.world.video.id,
        )
    ).all()
    assert {edge.downstream_locator["transaction_id"] for edge in edges} >= {
        summary["transaction_id"],
        second.result_summary["evaluation"]["transaction_id"],
    }


@pytest.mark.parametrize(
    "invalid", ["missing_column", "missing_mapping", "wrong_hash", "wrong_rows"]
)
def test_invalid_examples_are_refused_before_completion(
    harness: RunnerHarness,
    project: Project,
    invalid: str,
):
    candidate = _candidate(harness, project)
    run_id = harness.admit(**_evaluation_body(candidate, harness.world.video))
    lease = _claim(harness, run_id)["lease_token"]
    data, result = _report(harness, run_id)
    assert harness.upload(run_id, lease, data).status_code == 200
    if invalid == "missing_column":
        result["evaluation"]["comparisons"][0]["actual"] = "absent"
    elif invalid == "missing_mapping":
        del result["evaluation"]
    elif invalid == "wrong_hash":
        result["predictions"]["sha256"] = "0" * 64
    else:
        result["predictions"]["row_count"] = 99
    response = harness.complete(run_id, lease, result_manifest=result)
    assert response.status_code == 422, response.text
    assert _run(harness.session, run_id).result_manifest_key is None
