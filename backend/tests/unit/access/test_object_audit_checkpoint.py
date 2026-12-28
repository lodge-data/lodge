"""Resume only proven unchanged clean objects; preserve failures and isolation."""

import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from backend.scripts.ops import object_audit_checkpoint as state
from backend.scripts.ops import object_storage_malware_audit as audit

CONTEXT = "a" * 64


def test_checkpoint_reopens_only_clean_matching_versions(tmp_path):
    with state.campaign(tmp_path, CONTEXT, False) as (directory, _, checkpoint):
        checkpoint.save("secret-key", "v1", {"status": "clean"})
        for verdict in (
            "unverified",
            "cancelled",
            "changed-during-scan",
            "scanner-refused",
            "oversized",
        ):
            checkpoint.save(verdict, "v1", {"status": verdict})
        assert checkpoint.get("secret-key", "v2") is None
        assert checkpoint.get("secret-key", None) is None
    with state.campaign(tmp_path, CONTEXT, True) as (resumed, _, checkpoint):
        assert resumed == directory
        assert checkpoint.get("secret-key", "v1") == {"status": "clean"}
        for verdict in (
            "unverified",
            "cancelled",
            "changed-during-scan",
            "scanner-refused",
            "oversized",
        ):
            assert checkpoint.get(verdict, "v1") is None
        assert b"secret-key" not in (resumed / "checkpoint.sqlite3").read_bytes()


def test_completed_continuation_is_noop_but_weekly_and_runtime_changes_start_new(tmp_path):
    with state.campaign(tmp_path, CONTEXT, False) as (first, _, _):
        path = first / "summary.json"
        path.write_text(json.dumps({"status": "completed-clean"}))
        path.chmod(0o600)
    with state.campaign(tmp_path, CONTEXT, True) as result:
        assert result is None
    with state.campaign(tmp_path, CONTEXT, False) as (second, _, _):
        assert second != first
    with state.campaign(tmp_path, "b" * 64, True) as (third, _, checkpoint):
        assert third != second
        assert checkpoint.get("old", "v1") is None


def test_symlink_and_public_checkpoints_and_parallel_campaign_are_rejected(tmp_path):
    with state.campaign(tmp_path, CONTEXT, False) as (directory, _, _):
        with pytest.raises(BlockingIOError):
            with state.campaign(tmp_path, CONTEXT, True):
                pass
    path = directory / "checkpoint.sqlite3"
    path.chmod(0o644)
    with pytest.raises(PermissionError):
        with state.campaign(tmp_path, CONTEXT, True):
            pass
    path.unlink()
    path.symlink_to(tmp_path / "outside")
    with pytest.raises(PermissionError):
        with state.campaign(tmp_path, CONTEXT, True):
            pass


def test_batch_resume_rescans_overwrite_and_reader_failure(monkeypatch, tmp_path):
    version = {"one": "v1", "two": "v1"}
    scan = Mock(
        side_effect=lambda _storage, key, *_: {"status": "clean" if key == "one" else "unverified"}
    )
    monkeypatch.setattr(audit, "scan_object", scan)

    def unfinished_listing(_storage):
        yield from version.items()
        raise OSError("Unfinished listing")

    monkeypatch.setattr(audit, "versions", unfinished_listing)
    monkeypatch.setattr(audit, "current_version", lambda _, key: version[key])
    with state.campaign(tmp_path, CONTEXT, False) as (directory, run, checkpoint):
        assert audit.run_batch(None, directory, run, checkpoint, 10) == 1
    with state.campaign(tmp_path, CONTEXT, True) as (directory, run, checkpoint):
        assert audit.run_batch(None, directory, run, checkpoint, 10) == 1
        summary = json.loads((run / "summary.json").read_text())
        assert summary["reused"] == 1 and summary["scanned"] == 1
        assert summary["status"] == "incomplete"
    assert scan.call_count == 3
    version["one"] = "v2"
    with state.campaign(tmp_path, CONTEXT, True) as (directory, run, checkpoint):
        audit.run_batch(None, directory, run, checkpoint, 10)
        assert json.loads((run / "summary.json").read_text())["reused"] == 0
    assert scan.call_count == 5


def test_overwrite_during_scan_never_becomes_clean_checkpoint(monkeypatch, tmp_path):
    monkeypatch.setattr(audit, "versions", lambda _: iter([("one", "v1")]))
    monkeypatch.setattr(audit, "current_version", lambda *_: "v2")
    monkeypatch.setattr(audit, "scan_object", lambda *_: {"status": "clean"})
    with state.campaign(tmp_path, CONTEXT, False) as (directory, run, checkpoint):
        assert audit.run_batch(None, directory, run, checkpoint, 10) == 1
        assert checkpoint.get("one", "v1") is None
        assert json.loads((run / "summary.json").read_text())["verdicts"] == {
            "changed-during-scan": 1
        }


def test_local_provider_never_offers_cache_versions(tmp_path):
    assert list(state.versions(SimpleNamespace(list=lambda: iter(["one", "two"])))) == [
        ("one", None),
        ("two", None),
    ]


def test_azure_versions_keep_physical_keys_and_filter_only_health_probe():
    storage = object.__new__(state.AzureBlobBackend)
    storage._container = SimpleNamespace(
        list_blobs=lambda: iter(
            [
                SimpleNamespace(name="_health_probe", etag="health"),
                SimpleNamespace(name="tenants/a/private", etag="v1"),
            ]
        ),
        get_blob_client=lambda key: SimpleNamespace(
            get_blob_properties=lambda: SimpleNamespace(etag='"v1"')
        ),
    )
    wrapped = state.StorageQuotaBackend(storage, max_bytes=1)
    assert list(state.versions(wrapped)) == [("tenants/a/private", "v1")]
    assert list(state.versions(storage)) == [("tenants/a/private", "v1")]
    assert state.current_version(storage, "tenants/a/private") == "v1"


def test_stopped_batch_keeps_clean_prefix_and_scans_remaining_on_continuation(
    monkeypatch, tmp_path
):
    scans = []
    signal = audit.signal
    monkeypatch.setattr(audit, "versions", lambda _: iter([("one", "v1"), ("two", "v1")]))
    monkeypatch.setattr(audit, "current_version", lambda *_: "v1")

    def stop_after_one(_storage, key, *_):
        scans.append(key)
        if len(scans) == 1:
            signal.getsignal(signal.SIGTERM)(signal.SIGTERM, None)
        return {"status": "clean"}

    monkeypatch.setattr(audit, "scan_object", stop_after_one)
    with state.campaign(tmp_path, CONTEXT, False) as (directory, run, checkpoint):
        assert audit.run_batch(None, directory, run, checkpoint, 10) == 1
        assert json.loads((run / "summary.json").read_text())["status"] == "cancelled"
    with state.campaign(tmp_path, CONTEXT, True) as (directory, run, checkpoint):
        assert audit.run_batch(None, directory, run, checkpoint, 10) == 0
        assert scans == ["one", "two"]
        assert len((run / "objects.jsonl").read_text().splitlines()) == 2
        assert json.loads((run / "summary.json").read_text())["reused"] == 1


def test_finished_listing_with_failed_reads_is_not_a_clean_scan(monkeypatch, tmp_path):
    monkeypatch.setattr(audit, "versions", lambda _: iter([("one", "v1")]))
    monkeypatch.setattr(audit, "current_version", lambda *_: "v1")
    monkeypatch.setattr(audit, "scan_object", lambda *_: {"status": "unverified"})
    with state.campaign(tmp_path, CONTEXT, False) as (directory, run, checkpoint):
        assert audit.run_batch(None, directory, run, checkpoint, 10) == 1
        assert json.loads((run / "summary.json").read_text())["status"] == "completed-with-findings"
        assert checkpoint.get("one", "v1") is None
    with state.campaign(tmp_path, CONTEXT, True) as result:
        assert result is None
    with state.campaign(tmp_path, CONTEXT, False) as (next_week, _, _):
        assert next_week != directory


def test_launcher_campaign_context_ignores_release_image_and_rotates_on_storage_or_week():
    import importlib.util
    from pathlib import Path

    root = Path(__file__).resolve().parents[4]
    launcher_path = root / "scripts/security/security-object-store-audit.py"
    spec = importlib.util.spec_from_file_location("security_object_store_audit", launcher_path)
    assert spec is not None and spec.loader is not None
    launcher = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(launcher)

    base_env = [
        "LODGE_OBJECT_STORAGE_BACKEND=azure",
        "LODGE_OBJECT_STORAGE_AZURE_CONTAINER=lodge-objects",
        "LODGE_MALWARE_SCAN_URL=https://lodgeplatform.com/_lodge/malware-scan",
        "LODGE_WORKER_RELEASE=sha-aaa",
        "LODGE_BUILD_SHA=aaa",
    ]
    next_deploy_env = [
        "LODGE_OBJECT_STORAGE_BACKEND=azure",
        "LODGE_OBJECT_STORAGE_AZURE_CONTAINER=lodge-objects",
        "LODGE_MALWARE_SCAN_URL=https://lodgeplatform.com/_lodge/malware-scan",
        "LODGE_WORKER_RELEASE=sha-bbb",
        "LODGE_BUILD_SHA=bbb",
    ]
    changed_storage_env = [
        "LODGE_OBJECT_STORAGE_BACKEND=azure",
        "LODGE_OBJECT_STORAGE_AZURE_CONTAINER=lodge-objects-v2",
        "LODGE_MALWARE_SCAN_URL=https://lodgeplatform.com/_lodge/malware-scan",
        "LODGE_WORKER_RELEASE=sha-aaa",
    ]

    c1 = launcher.campaign_context(base_env, week="2026-12-20", script_source="v1")
    c2 = launcher.campaign_context(next_deploy_env, week="2026-12-20", script_source="v1")
    c_storage = launcher.campaign_context(
        changed_storage_env, week="2026-12-20", script_source="v1"
    )
    c_week = launcher.campaign_context(base_env, week="2026-12-27", script_source="v1")
    assert c1 == c2
    assert c1 != c_storage
    assert c1 != c_week


def _finish(directory, status, verdicts):
    run = next(path for path in (directory / "runs").iterdir())
    (run / "objects.jsonl").write_text("{}\n")
    for folder in (directory, run):
        path = folder / "summary.json"
        path.write_text(json.dumps({"status": status, "verdicts": verdicts}))
        path.chmod(0o600)
    return run / "objects.jsonl"


@pytest.mark.parametrize(
    ("status", "verdicts", "journal_kept"),
    [
        ("batch-limit", {"clean": 5, "cancelled": 1}, False),
        ("batch-limit", {"clean": 5, "scanner-refused": 1}, True),
        ("completed-with-findings", {"clean": 5, "oversized": 1}, True),
    ],
)
def test_new_campaign_drops_superseded_working_files_but_keeps_evidence(
    tmp_path, status, verdicts, journal_kept
):
    with state.campaign(tmp_path, CONTEXT, False) as (old, _, _):
        journal = _finish(old, status, verdicts)
    unrelated = tmp_path / "operator-notes"
    unrelated.mkdir()
    (unrelated / "checkpoint.sqlite3").write_text("keep")
    with state.campaign(tmp_path, "b" * 64, False) as (new, _, _):
        assert new != old
        assert (new / "checkpoint.sqlite3").exists()
    assert not (old / "checkpoint.sqlite3").exists()
    assert (old / "summary.json").exists()
    assert journal.exists() is journal_kept
    assert (unrelated / "checkpoint.sqlite3").exists()


def test_resuming_keeps_the_active_checkpoint_and_unreadable_reports_do_not_stop_it(tmp_path):
    broken = tmp_path / "00000000-0000-0000-0000-000000000001"
    broken.mkdir()
    (broken / "summary.json").write_text("not json")
    with state.campaign(tmp_path, CONTEXT, False) as (first, _, checkpoint):
        checkpoint.save("key", "v1", {"status": "clean"})
        journal = _finish(first, "batch-limit", {"clean": 1})
    with state.campaign(tmp_path, CONTEXT, True) as (resumed, _, checkpoint):
        assert resumed == first
        assert checkpoint.get("key", "v1") == {"status": "clean"}
    assert journal.exists() and (broken / "summary.json").exists()
