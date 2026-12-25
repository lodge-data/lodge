"""The host uploads all examples alongside the evaluator's column mappings."""

import json
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from lodge_runner_host.outputs import OutputError, OutputUploader


class Client:
    def upload_output(self, _run, _lease, _name, path, size):
        import hashlib

        return {"size_bytes": size, "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}


def test_evaluation_uploads_examples_and_preserves_structured_values(tmp_path: Path):
    (tmp_path / "metrics.json").write_text('{"accuracy": 0.5}')
    mapping = {
        "schema_version": 1,
        "comparisons": [
            {"label": "Events", "prediction": "predicted", "actual": "actual", "kind": "time"},
        ],
    }
    (tmp_path / "evaluation.json").write_text(json.dumps(mapping))
    pq.write_table(
        pa.table({"predicted": [[1.25, 2.5]], "actual": [[1.5]]}), tmp_path / "predictions.parquet"
    )
    # OutputUploader only needs these immutable claim identities.
    from types import SimpleNamespace

    uploader = OutputUploader(Client(), SimpleNamespace(run_id="run", lease_token="lease"))
    result = uploader.evaluation(
        SimpleNamespace(run_id="run", model_id="model", run_kind="evaluate"), tmp_path
    )
    assert result["evaluation"] == mapping
    assert result["predictions"]["row_count"] == 1
    assert result["predictions"]["columns"] == ["predicted", "actual"]


@pytest.mark.parametrize("name", ["predictions.parquet", "evaluation.json"])
def test_partial_examples_fail_instead_of_dropping_evidence(tmp_path: Path, name: str):
    from types import SimpleNamespace

    (tmp_path / "metrics.json").write_text('{"accuracy": 0.5}')
    (tmp_path / name).write_text("{}")
    uploader = OutputUploader(Client(), SimpleNamespace(run_id="run", lease_token="lease"))
    with pytest.raises(OutputError, match="did not write"):
        uploader.evaluation(
            SimpleNamespace(run_id="run", model_id="model", run_kind="evaluate"), tmp_path
        )
