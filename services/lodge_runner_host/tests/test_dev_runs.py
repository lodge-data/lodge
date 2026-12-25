"""Evaluation and training runs, draft source overlays, and the run log."""

from __future__ import annotations

import hashlib
import io
import json
import zipfile
from pathlib import Path
from typing import Any

import pytest

from lodge_runner_host.tests.fakes import (
    BUNDLE_URL,
    OVERLAY_URL,
    VIDEO_URL,
    Blob,
    FakeLodge,
    bundle_files,
    make_claim,
    make_tar_gz,
    run_host,
    sha256_hex,
)

VIDEO = bytes(range(256)) * 40
DEV_SPEC = {
    "schema_version": 1,
    "entrypoint": ["python", "-m", "fakemodel"],
    "entrypoints": {
        "evaluate": ["python", "-m", "fakemodel"],
        "train": ["python", "-m", "fakemodel"],
    },
    "inputs": {
        "prediction": "video",
        "evaluation": "video",
        "train": "video",
        "context": "datatable",
    },
    "outputs": {"predictions": {"format": "parquet"}, "metrics": {"format": "json"}},
}
OUTPUTS = {
    "evaluate": {"metrics": {"format": "json", "filename": "metrics.json"}},
    "train": {
        "bundle": {"format": "archive", "filenames": ["model-bundle.zip", "model-bundle.tar.gz"]},
        "metrics": {"format": "json", "filename": "metrics.json", "optional": True},
    },
}


def _dev_claim(
    fake: FakeLodge,
    run_kind: str,
    params: dict[str, Any],
    *,
    spec: dict[str, Any] | None = DEV_SPEC,
    overlay: bytes | None = None,
) -> dict[str, Any]:
    bundle = make_tar_gz(bundle_files(spec))
    fake.blobs[BUNDLE_URL] = Blob(bundle)
    fake.blobs[VIDEO_URL] = Blob(VIDEO)
    claim = make_claim(bundle=bundle, video=VIDEO, table=b"unused", params=params)
    manifest = claim["manifest"]
    manifest["run_kind"] = run_kind
    manifest["inputs"] = [
        {**manifest["inputs"][0], "role": {"evaluate": "evaluation"}.get(run_kind, run_kind)}
    ]
    manifest["outputs"] = OUTPUTS[run_kind]
    if overlay is not None:
        fake.blobs[OVERLAY_URL] = Blob(overlay)
        manifest["source_overlay"] = {
            "url": OVERLAY_URL,
            "sha256": sha256_hex(overlay),
            "size_bytes": len(overlay),
        }
    fake.claim_responses.append(claim)
    return claim


def test_an_evaluation_reports_the_metrics_the_model_wrote(fake: FakeLodge, tmp_path: Path) -> None:
    claim = _dev_claim(fake, "evaluate", {"mode": "evaluate"})

    assert run_host(fake, tmp_path / "work") == 0

    complete = fake.completes[0]
    assert complete["status"] == "succeeded", complete
    assert complete["result_manifest"] == {
        "schema_version": 1,
        "status": "succeeded",
        "run_id": claim["run_id"],
        "model_id": claim["manifest"]["model_id"],
        "run_kind": "evaluate",
        "metrics": {"recall": 0.5, "events": 3},
    }
    assert set(fake.uploads) == {"run.log"}


@pytest.mark.parametrize(
    ("metrics_text", "message"),
    [
        ("[1, 2]", "must be a JSON object"),
        ("{}", "must be a JSON object"),
        ('{"recall": NaN}', "must be a finite number"),
        ('{"recall": true}', "must be a finite number"),
        ('{"recall": "high"}', "must be a finite number"),
        ("not json", "not valid JSON"),
    ],
)
def test_unusable_metrics_fail_the_run(
    fake: FakeLodge, tmp_path: Path, metrics_text: str, message: str
) -> None:
    _dev_claim(fake, "evaluate", {"mode": "evaluate", "metrics_text": metrics_text})

    assert run_host(fake, tmp_path / "work") == 0

    complete = fake.completes[0]
    assert complete["status"] == "failed"
    assert message in complete["error_message"]


def test_training_uploads_the_bundle_in_ordered_parts(fake: FakeLodge, tmp_path: Path) -> None:
    claim = _dev_claim(fake, "train", {"mode": "train", "metrics_text": '{"loss": 0.25}'})

    assert run_host(fake, tmp_path / "work", bundle_part_bytes=700) == 0

    complete = fake.completes[0]
    assert complete["status"] == "succeeded", complete
    result = complete["result_manifest"]
    assert result["run_kind"] == "train" and result["metrics"] == {"loss": 0.25}
    bundle = result["bundle"]
    assert bundle["filename"] == "model-bundle.zip"
    assert len(bundle["parts"]) > 3
    assert [part["filename"] for part in bundle["parts"]] == [
        f"model-bundle.zip.part{index:04d}" for index in range(len(bundle["parts"]))
    ]
    assert all(part["size_bytes"] <= 700 for part in bundle["parts"])
    whole = b"".join(fake.uploads[part["filename"]] for part in bundle["parts"])
    assert hashlib.sha256(whole).hexdigest() == bundle["sha256"]
    assert len(whole) == bundle["size_bytes"] == sum(p["size_bytes"] for p in bundle["parts"])
    assert "weights.bin" in zipfile.ZipFile(io.BytesIO(whole)).namelist()
    assert claim["run_id"] == result["run_id"]
    assert not any(name.startswith(".") for name in fake.uploads)


def test_training_that_writes_no_bundle_fails(fake: FakeLodge, tmp_path: Path) -> None:
    _dev_claim(fake, "train", {"mode": "no_output"})

    assert run_host(fake, tmp_path / "work") == 0

    complete = fake.completes[0]
    assert complete["status"] == "failed"
    assert "model-bundle.zip or model-bundle.tar.gz" in complete["error_message"]


def test_a_bundle_without_the_requested_entrypoint_fails_clearly(
    fake: FakeLodge, tmp_path: Path
) -> None:
    spec = {key: value for key, value in DEV_SPEC.items() if key != "entrypoints"}
    _dev_claim(fake, "evaluate", {"mode": "evaluate"}, spec=spec)

    assert run_host(fake, tmp_path / "work") == 0

    complete = fake.completes[0]
    assert complete["status"] == "failed"
    assert "defines no entrypoint for evaluate" in complete["error_message"]


def test_a_run_of_this_kind_needs_its_own_input(fake: FakeLodge, tmp_path: Path) -> None:
    claim = _dev_claim(fake, "evaluate", {"mode": "evaluate"})
    claim["manifest"]["inputs"][0]["role"] = "prediction"

    assert run_host(fake, tmp_path / "work") == 0

    complete = fake.completes[0]
    assert complete["status"] == "failed"
    assert "evaluation" in complete["error_message"]


def test_draft_source_is_laid_over_the_bundle_before_the_run(
    fake: FakeLodge, tmp_path: Path
) -> None:
    probe = tmp_path / "probe.json"
    overlay = json.dumps(
        {"files": {"fakemodel/notes/draft.txt": "edited in Lodge"}, "delete": ["fakemodel/gone.py"]}
    ).encode()
    _dev_claim(
        fake,
        "evaluate",
        {"mode": "overlay", "probe": str(probe), "file": "fakemodel/notes/draft.txt"},
        overlay=overlay,
    )

    assert run_host(fake, tmp_path / "work") == 0

    assert json.loads(probe.read_text())["overlaid"] == "edited in Lodge"
    assert fake.completes[0]["status"] != "lease_lost"


@pytest.mark.parametrize(
    "document",
    [
        {"files": {"../escape.py": "x"}, "delete": []},
        {"files": {"/etc/cron.d/x": "x"}, "delete": []},
        {"files": {"a\\b.py": "x"}, "delete": []},
        {"files": {}, "delete": ["../gone"]},
        {"files": {"a.py": 3}, "delete": []},
        {"files": [], "delete": []},
    ],
)
def test_an_unsafe_draft_source_is_refused(
    fake: FakeLodge, tmp_path: Path, document: dict[str, Any]
) -> None:
    _dev_claim(fake, "evaluate", {"mode": "evaluate"}, overlay=json.dumps(document).encode())

    assert run_host(fake, tmp_path / "work") == 0

    complete = fake.completes[0]
    assert complete["status"] == "failed"
    assert "draft source" in complete["error_message"]
    assert list((tmp_path / "work" / "runs").iterdir()) == []


def test_a_draft_cannot_write_through_a_link_in_the_bundle(fake: FakeLodge, tmp_path: Path) -> None:
    import tarfile

    from lodge_runner_host.tests.fakes import add_member

    claim = _dev_claim(
        fake,
        "evaluate",
        {"mode": "evaluate"},
        overlay=json.dumps({"files": {"fakemodel/data/x.py": "x"}, "delete": []}).encode(),
    )
    bundle = make_tar_gz(
        bundle_files(DEV_SPEC),
        lambda tar: add_member(tar, "fakemodel/data", tarfile.SYMTYPE, "."),
    )
    fake.blobs[BUNDLE_URL] = Blob(bundle)
    version = claim["manifest"]["model_version"]
    version["artifact_sha256"], version["artifact_size_bytes"] = sha256_hex(bundle), len(bundle)

    assert run_host(fake, tmp_path / "work") == 0

    complete = fake.completes[0]
    assert complete["status"] == "failed"
    assert "passes through a link" in complete["error_message"]


def test_the_run_log_keeps_the_end_of_a_long_output_and_says_so(
    fake: FakeLodge, tmp_path: Path
) -> None:
    _dev_claim(fake, "evaluate", {"mode": "noisy"})

    assert run_host(fake, tmp_path / "work") == 0

    log = fake.uploads["run.log"].decode()
    assert log.startswith("[log truncated: showing the last 1048576 of ")
    assert "the runner host's own log holds all of it" in log.splitlines()[0]
    assert log.rstrip().endswith("x" * 90)
    assert "line 19999 " in log and "line 00000 " not in log
    assert len(fake.uploads["run.log"]) < 1024 * 1024 + 300
    assert fake.completes[0]["status"] == "failed"  # noisy writes no metrics
