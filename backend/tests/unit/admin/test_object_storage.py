"""Unit tests for the object-storage abstraction + local backend.

Local backend exercised behaviorally; S3 backend's lazy-import
guard verified by asserting a helpful error when boto3 is absent
(the test suite intentionally doesn't depend on boto3, so this
runs in every environment).
"""

from __future__ import annotations

from pathlib import Path

import pytest

from backend.modules.object_storage import (
    InvalidObjectKeyError,
    LocalFilesystemBackend,
    ObjectNotFoundError,
    StoredObject,
    validate_object_key,
)

pytestmark = pytest.mark.unit


class TestValidateObjectKey:
    @pytest.mark.parametrize(
        "bad",
        [
            "",
            "/leading-slash",
            "..",
            "foo/..",
            "foo/../bar",
            "foo//bar",
            "foo/",
            "with\\backslash",
            "with\x00null",
            "with\rcr",
            "with\nlf",
            "x" * 2000,
        ],
    )
    def test_rejects(self, bad: str) -> None:
        with pytest.raises(InvalidObjectKeyError):
            validate_object_key(bad)

    @pytest.mark.parametrize(
        "good",
        [
            "a",
            "folder/file.pdf",
            "documents/abc/body.bin",
            "deep/nested/structure/value.json",
            "file-with-dashes_and_underscores.123",
        ],
    )
    def test_accepts(self, good: str) -> None:
        validate_object_key(good)  # does not raise


class TestLocalBackend:
    def test_put_get_roundtrip(self, tmp_path: Path) -> None:
        be = LocalFilesystemBackend(tmp_path)
        result = be.put("foo/bar.bin", b"hello world", content_type="application/octet-stream")
        assert isinstance(result, StoredObject)
        assert result.size == 11
        assert result.content_type == "application/octet-stream"
        assert be.get("foo/bar.bin") == b"hello world"

    def test_overwrite_is_atomic(self, tmp_path: Path) -> None:
        be = LocalFilesystemBackend(tmp_path)
        be.put("k", b"v1")
        be.put("k", b"v2")
        assert be.get("k") == b"v2"

    def test_get_missing_raises(self, tmp_path: Path) -> None:
        be = LocalFilesystemBackend(tmp_path)
        with pytest.raises(ObjectNotFoundError):
            be.get("nope.bin")

    def test_delete_idempotent(self, tmp_path: Path) -> None:
        be = LocalFilesystemBackend(tmp_path)
        be.put("k", b"x")
        be.delete("k")
        # Second delete is a no-op.
        be.delete("k")
        assert not be.exists("k")

    def test_exists(self, tmp_path: Path) -> None:
        be = LocalFilesystemBackend(tmp_path)
        assert be.exists("k") is False
        be.put("k", b"x")
        assert be.exists("k") is True

    def test_list_under_prefix(self, tmp_path: Path) -> None:
        be = LocalFilesystemBackend(tmp_path)
        be.put("folder/a", b"1")
        be.put("folder/b", b"2")
        be.put("other/c", b"3")
        listed = sorted(be.list("folder"))
        assert listed == ["folder/a", "folder/b"]

    def test_list_empty_prefix_returns_all(self, tmp_path: Path) -> None:
        be = LocalFilesystemBackend(tmp_path)
        be.put("a", b"1")
        be.put("b/c", b"2")
        assert sorted(be.list()) == ["a", "b/c"]

    def test_list_nonexistent_prefix_is_empty(self, tmp_path: Path) -> None:
        be = LocalFilesystemBackend(tmp_path)
        assert list(be.list("nope")) == []

    def test_stream_put(self, tmp_path: Path) -> None:
        import io

        be = LocalFilesystemBackend(tmp_path)
        stream = io.BytesIO(b"stream-payload")
        result = be.put("s", stream)
        assert result.size == len(b"stream-payload")
        assert be.get("s") == b"stream-payload"

    def test_path_traversal_rejected_at_validator(self, tmp_path: Path) -> None:
        be = LocalFilesystemBackend(tmp_path)
        # Validator catches the ``..`` segment before disk is touched.
        with pytest.raises(InvalidObjectKeyError):
            be.put("../escape.txt", b"bad")

    def test_symlink_escape_caught_by_resolve(self, tmp_path: Path) -> None:
        # Place a symlink *inside* the backend root that points
        # outside. Key validation can't see this (the key is
        # "safe-looking" like ``link/file``); the resolve-based
        # check catches it.
        outside = tmp_path.parent / "outside"
        outside.mkdir(exist_ok=True)
        root = tmp_path / "root"
        root.mkdir()
        (root / "link").symlink_to(outside)
        be = LocalFilesystemBackend(root)
        with pytest.raises(InvalidObjectKeyError):
            be.put("link/file.bin", b"data")

    def test_partial_temp_hidden_from_list(self, tmp_path: Path) -> None:
        # Simulate an interrupted put by hand-placing a
        # ``.partial`` file. It should not appear in list().
        be = LocalFilesystemBackend(tmp_path)
        (tmp_path / ".orphan.abcd.partial").write_bytes(b"x")
        assert list(be.list()) == []

    def test_generate_download_url_builds_signed_token(self, tmp_path: Path) -> None:
        from backend.modules.object_storage.signing import verify_download_token

        secret = "sentinel-e2e-signing"
        be = LocalFilesystemBackend(tmp_path, signing_secret=secret)
        be.put("folder/file.bin", b"payload")
        url = be.generate_download_url("folder/file.bin", expires_in_seconds=60)
        assert url.startswith("/api/objects/")
        token = url.rsplit("/", 1)[-1]
        assert verify_download_token(token, secret=secret) == "folder/file.bin"

    def test_generate_download_url_requires_secret(self, tmp_path: Path) -> None:
        from backend.modules.object_storage import ObjectStorageError

        be = LocalFilesystemBackend(tmp_path)  # no signing_secret
        with pytest.raises(ObjectStorageError, match="signing_secret"):
            be.generate_download_url("k", expires_in_seconds=60)

    def test_generate_download_url_rejects_bad_key(self, tmp_path: Path) -> None:
        be = LocalFilesystemBackend(tmp_path, signing_secret="s")
        with pytest.raises(InvalidObjectKeyError):
            be.generate_download_url("../escape", expires_in_seconds=60)

    def test_generate_download_url_rejects_nonpositive_expiry(self, tmp_path: Path) -> None:
        be = LocalFilesystemBackend(tmp_path, signing_secret="s")
        with pytest.raises(ValueError):
            be.generate_download_url("k", expires_in_seconds=0)

    def test_concurrent_puts_same_key_do_not_collide(self, tmp_path: Path) -> None:
        # Deterministic temp names would have let two concurrent
        # writers clobber each other's partial; NamedTemporaryFile
        # gives each call a unique suffix so both writes complete
        # independently and the "last replace wins" outcome is
        # well-defined.
        import threading

        be = LocalFilesystemBackend(tmp_path)
        barrier = threading.Barrier(2)

        def writer(payload: bytes) -> None:
            barrier.wait()
            be.put("shared-key", payload)

        t1 = threading.Thread(target=writer, args=(b"A" * 1000,))
        t2 = threading.Thread(target=writer, args=(b"B" * 1000,))
        t1.start()
        t2.start()
        t1.join()
        t2.join()
        # Whichever won, the file must exist + be complete
        # (not half-written) — assert one of the two intended
        # payloads, never an interleaved mix.
        final = be.get("shared-key")
        assert final in (b"A" * 1000, b"B" * 1000)
        # No orphaned partials should remain after both writes
        # completed successfully.
        leftover = [p for p in tmp_path.iterdir() if ".partial" in p.name]
        assert leftover == []

    def test_put_cleans_up_partial_on_stream_error(self, tmp_path: Path) -> None:
        import io

        class _Boom(io.RawIOBase):
            def readable(self) -> bool:
                return True

            def read(self, _size: int = -1) -> bytes:
                raise RuntimeError("stream exploded mid-read")

        be = LocalFilesystemBackend(tmp_path)
        with pytest.raises(RuntimeError):
            be.put("target", _Boom())  # type: ignore[arg-type]
        # No orphaned partials after an exception.
        leftover = [p for p in tmp_path.iterdir() if ".partial" in p.name]
        assert leftover == []

    def test_list_skips_symlinked_subtree_pointing_outside(self, tmp_path: Path) -> None:
        root = tmp_path / "root"
        root.mkdir()
        outside = tmp_path / "outside"
        outside.mkdir()
        (outside / "leak.bin").write_bytes(b"should-not-leak")
        (root / "linkdir").symlink_to(outside, target_is_directory=True)
        # A real object inside root should still list.
        be = LocalFilesystemBackend(root)
        be.put("real/file.bin", b"ok")
        listed = sorted(be.list())
        assert "real/file.bin" in listed
        assert not any("leak" in k for k in listed)

    def test_health_check_ok(self, tmp_path: Path) -> None:
        be = LocalFilesystemBackend(tmp_path)
        health = be.health_check()
        assert health.backend_type == "local"
        assert health.writable is True
        assert health.error is None
        # Probe cleaned up — nothing left behind.
        assert list(be.list()) == []

    def test_health_check_surfaces_error(self, tmp_path: Path) -> None:
        # Point the backend at a path that's a file, not a directory;
        # the probe's mkdir(parents=True, exist_ok=True) raises
        # FileExistsError (not-a-directory) and the wrapper must
        # surface the error string rather than re-raise.
        blocker = tmp_path / "blocker"
        blocker.write_bytes(b"x")
        be = LocalFilesystemBackend(blocker)
        health = be.health_check()
        assert health.writable is False
        assert health.error  # non-empty diagnostic

    def test_leftover_probe_key_hidden_from_list(self, tmp_path: Path) -> None:
        # Simulate a crashed health check by hand-placing a
        # ``.health_probe`` file. Subsequent list() calls must
        # not yield it — a ghost probe key in results would
        # confuse any caller consuming the listing.
        be = LocalFilesystemBackend(tmp_path)
        (tmp_path / ".health_probe").write_bytes(b"leftover")
        be.put("real/a.bin", b"x")
        listed = sorted(be.list())
        assert listed == ["real/a.bin"]


class TestStoredObjectFrozen:
    def test_frozen_dataclass(self) -> None:
        obj = StoredObject(key="k", size=1, content_type=None)
        with pytest.raises(Exception):
            obj.size = 2  # type: ignore[misc]


class TestS3LazyImport:
    def test_s3_backend_surface_import_error_when_boto3_missing(self, monkeypatch) -> None:
        import sys

        monkeypatch.setitem(sys.modules, "boto3", None)
        from backend.modules.object_storage import S3Backend, S3BackendUnavailableError

        with pytest.raises(S3BackendUnavailableError) as excinfo:
            S3Backend(bucket="any")
        assert "pip install boto3" in str(excinfo.value)


class TestFactory:
    def test_local_backend_from_settings(self, tmp_path: Path) -> None:
        from backend.config import Settings
        from backend.modules.object_storage import get_object_storage

        cfg = Settings(
            object_storage_backend="local",
            object_storage_local_root=str(tmp_path),
        )
        be = get_object_storage(cfg)
        from backend.modules.object_storage.metering import MeteredStorageBackend

        assert isinstance(be, MeteredStorageBackend)
        assert isinstance(be.inner._inner, LocalFilesystemBackend)
        assert be.inner._inner.root == tmp_path.resolve()

    def test_local_falls_back_to_storage_root(self, tmp_path: Path) -> None:
        from backend.config import Settings
        from backend.modules.object_storage import get_object_storage

        cfg = Settings(
            object_storage_backend="local",
            object_storage_local_root="",
            storage_root=str(tmp_path),
        )
        be = get_object_storage(cfg)
        from backend.modules.object_storage.metering import MeteredStorageBackend

        assert isinstance(be, MeteredStorageBackend)
        assert isinstance(be.inner._inner, LocalFilesystemBackend)
        assert be.inner._inner.root == tmp_path.resolve()

    def test_unencrypted_storage_warning_logs_once(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        from backend.config import Settings
        from backend.modules.object_storage import get_object_storage
        from backend.modules.object_storage.factory import _UNENCRYPTED_WARNING_KEYS

        cfg = Settings(
            object_storage_backend="local",
            object_storage_local_root=str(tmp_path),
            object_storage_encryption_key="",
        )
        _UNENCRYPTED_WARNING_KEYS.clear()

        with caplog.at_level("WARNING", logger="backend.modules.object_storage.factory"):
            get_object_storage(cfg)
            get_object_storage(cfg)

        warnings = [
            record
            for record in caplog.records
            if "Object storage configured without object_storage_encryption_key"
            in record.getMessage()
        ]
        assert len(warnings) == 1

    def test_unknown_backend_raises(self) -> None:
        from backend.config import Settings
        from backend.modules.object_storage import UnknownBackendError, get_object_storage

        cfg = Settings(object_storage_backend="minio-raw")
        with pytest.raises(UnknownBackendError):
            get_object_storage(cfg)
