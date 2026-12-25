"""End-to-end runs against the fake Lodge: tar.gz and zip bundles."""

from __future__ import annotations

import io
import json
import logging
from pathlib import Path

import pyarrow.parquet as pq
import pytest

from lodge_runner_host import __version__
from lodge_runner_host.tests.fakes import (
    BUNDLE_URL,
    LABEL,
    TABLE_URL,
    TOKEN,
    VIDEO_URL,
    Blob,
    FakeLodge,
    bundle_files,
    make_claim,
    make_tar_gz,
    make_zip,
    run_host,
    sha256_hex,
)

VIDEO = bytes(range(256)) * 40
TABLE = b"PAR1-context-table-bytes"


def _serve(fake: FakeLodge, bundle: bytes) -> None:
    fake.blobs[BUNDLE_URL] = Blob(bundle)
    fake.blobs[VIDEO_URL] = Blob(VIDEO)
    fake.blobs[TABLE_URL] = Blob(TABLE)


@pytest.mark.parametrize("artifact_format", ["tar.gz", "zip"])
def test_full_run_succeeds(
    fake: FakeLodge, tmp_path: Path, caplog: pytest.LogCaptureFixture, artifact_format: str
) -> None:
    caplog.set_level(logging.DEBUG)
    files = bundle_files()
    bundle = make_tar_gz(files) if artifact_format == "tar.gz" else make_zip(files)
    _serve(fake, bundle)
    probe = tmp_path / "probe.json"
    claim = make_claim(
        bundle=bundle,
        video=VIDEO,
        table=TABLE,
        params={"mode": "ok", "probe": str(probe)},
        artifact_format=artifact_format,
    )
    fake.claim_responses.append(claim)
    workdir = tmp_path / "work"

    assert run_host(fake, workdir) == 0

    assert fake.claim_bodies == [{"labels": [LABEL], "runner_version": __version__}]
    # Heartbeats started in the download phase and carried the child's progress.
    assert fake.heartbeats[0]["phase"] == "downloading"
    assert all(beat["lease_token"] == claim["lease_token"] for beat in fake.heartbeats)
    inference = [beat for beat in fake.heartbeats if beat["phase"] == "inference"]
    assert inference, fake.heartbeats
    assert inference[-1]["progress"]["percent"] == 100.0
    assert inference[-1]["progress"]["message"] == "m" * 2000

    # The upload is the parquet the child wrote, streamed with the lease header.
    uploaded = fake.uploads["predictions.parquet"]
    table = pq.read_table(io.BytesIO(uploaded))
    assert table.column_names == ["frame", "label"]
    assert table.num_rows == 3
    headers = fake.upload_headers_for("predictions.parquet")
    assert headers["x-lodge-lease-token"] == claim["lease_token"]
    assert headers["content-length"] == str(len(uploaded))
    assert headers["content-type"] == "application/octet-stream"

    # The console output is kept beside the predictions, plain lines included.
    log_text = fake.uploads["run.log"].decode()
    assert "plain line with" in log_text and '"phase": "loading"' in log_text
    assert set(fake.uploads) == {"predictions.parquet", "run.log"}

    assert len(fake.completes) == 1
    complete = fake.completes[0]
    assert complete["status"] == "succeeded"
    assert complete["error_message"] is None
    assert complete["result_manifest"] == {
        "schema_version": 1,
        "status": "succeeded",
        "run_id": claim["run_id"],
        "model_id": claim["manifest"]["model_id"],
        "run_kind": "batch_predict",
        "predictions": {
            "filename": "predictions.parquet",
            "sha256": sha256_hex(uploaded),
            "size_bytes": len(uploaded),
            "row_count": 3,
            "columns": ["frame", "label"],
        },
    }

    # The child saw the local manifest, ran from the bundle dir, without the token.
    record = json.loads(probe.read_text())
    run_dir = workdir.resolve() / "runs" / claim["run_id"]
    assert Path(record["cwd"]).resolve() == run_dir / "bundle"
    assert record["env_has_token"] is False
    assert record["pgid"] == record["pid"]
    assert record["argv"][-4:] == [
        "--manifest",
        str(workdir / "runs" / claim["run_id"] / "manifest.json"),
        "--out",
        str(workdir / "runs" / claim["run_id"] / "out"),
    ]
    local = record["manifest"]
    assert local["output_dir"] == str(workdir / "runs" / claim["run_id"] / "out")
    assert local["model_version"]["path"] == str(workdir / "runs" / claim["run_id"] / "bundle")
    assert [Path(item["path"]).parent.name for item in local["inputs"]] == ["inputs", "inputs"]
    assert local["parameters"]["mode"] == "ok"
    assert bytes.fromhex(record["inputs"]["prediction"]) == VIDEO
    assert bytes.fromhex(record["inputs"]["context"]) == TABLE

    # Capability URLs never received the runner token; API calls always did.
    for path, auth in fake.auth_headers:
        if path in (BUNDLE_URL, VIDEO_URL, TABLE_URL):
            assert auth is None
        else:
            assert auth == f"Bearer {TOKEN}"

    # Run directory is gone; logs never carry secrets.
    assert list((workdir / "runs").iterdir()) == []
    text = caplog.text
    assert TOKEN not in text
    assert "capabilitysecret" not in text
    assert "/api/media/<redacted>" in text
    assert "entrypoint stdout: plain line with" in text


def test_null_input_sha_verifies_size_only(
    fake: FakeLodge, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)
    bundle = make_tar_gz(bundle_files())
    _serve(fake, bundle)
    fake.claim_responses.append(
        make_claim(bundle=bundle, video=VIDEO, table=TABLE, params={"linger": 0}, video_sha=None)
    )

    assert run_host(fake, tmp_path / "work") == 0

    assert fake.completes[0]["status"] == "succeeded"
    assert "input 'prediction': Lodge sent no sha256; verified size only" in caplog.text


def test_tar_bundle_with_internal_symlink_runs(fake: FakeLodge, tmp_path: Path) -> None:
    import tarfile

    from lodge_runner_host.tests.fakes import add_member

    bundle = make_tar_gz(
        bundle_files(),
        lambda tar: add_member(tar, "fakemodel/alias.py", tarfile.SYMTYPE, "__init__.py"),
    )
    _serve(fake, bundle)
    fake.claim_responses.append(
        make_claim(bundle=bundle, video=VIDEO, table=TABLE, params={"linger": 0})
    )

    assert run_host(fake, tmp_path / "work") == 0
    assert fake.completes[0]["status"] == "succeeded"


def test_a_run_without_its_optional_context_table_succeeds(fake: FakeLodge, tmp_path: Path) -> None:
    bundle = make_tar_gz(bundle_files())
    _serve(fake, bundle)
    probe = tmp_path / "probe.json"
    claim = make_claim(
        bundle=bundle, video=VIDEO, table=TABLE, params={"mode": "ok", "probe": str(probe)}
    )
    claim["manifest"]["inputs"] = claim["manifest"]["inputs"][:1]
    fake.claim_responses.append(claim)

    assert run_host(fake, tmp_path / "work") == 0

    assert fake.completes[0]["status"] == "succeeded", fake.completes
    record = json.loads(probe.read_text())
    assert set(record["inputs"]) == {"prediction"}


def test_a_run_missing_its_prediction_input_fails(fake: FakeLodge, tmp_path: Path) -> None:
    bundle = make_tar_gz(bundle_files())
    _serve(fake, bundle)
    claim = make_claim(bundle=bundle, video=VIDEO, table=TABLE, params={"mode": "ok"})
    claim["manifest"]["inputs"] = claim["manifest"]["inputs"][1:]
    fake.claim_responses.append(claim)

    assert run_host(fake, tmp_path / "work") == 0

    assert fake.completes[0]["status"] == "failed"
    assert "prediction" in fake.completes[0]["error_message"]
