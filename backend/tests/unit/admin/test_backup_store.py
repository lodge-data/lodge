from __future__ import annotations

import sys
import types
from datetime import datetime, timezone
from pathlib import Path

import pytest

from backend.core.ops.backup.store import BackupStorageError, LocalBackupStore, S3BackupStore


class _FakeBody:
    def __init__(self, data: bytes) -> None:
        self._data = data

    def read(self) -> bytes:
        return self._data

    def iter_chunks(self, chunk_size: int):
        for start in range(0, len(self._data), chunk_size):
            yield self._data[start : start + chunk_size]


class _FakePaginator:
    def __init__(self, client: "_FakeS3Client") -> None:
        self._client = client

    def paginate(self, *, Bucket: str, Prefix: str):
        del Bucket
        yield {
            "Contents": [
                {
                    "Key": key,
                    "Size": len(value),
                    "LastModified": self._client.modified[key],
                }
                for key, value in self._client.objects.items()
                if key.startswith(Prefix)
            ]
        }


class _FakeS3Client:
    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}
        self.modified: dict[str, datetime] = {}
        self.upload_extra_args: dict[str, str] | None = None

    def get_paginator(self, name: str) -> _FakePaginator:
        assert name == "list_objects_v2"
        return _FakePaginator(self)

    def upload_file(self, **kwargs) -> None:
        path = Path(kwargs["Filename"])
        key = kwargs["Key"]
        self.objects[key] = path.read_bytes()
        self.modified[key] = datetime(2026, 1, 1, tzinfo=timezone.utc)
        self.upload_extra_args = kwargs.get("ExtraArgs")

    def download_file(self, **kwargs) -> None:
        key = kwargs["Key"]
        Path(kwargs["Filename"]).write_bytes(self.objects[key])

    def head_object(self, *, Bucket: str, Key: str):
        del Bucket
        if Key not in self.objects:
            raise AssertionError("unexpected missing key")
        return {
            "ContentLength": len(self.objects[Key]),
            "LastModified": self.modified[Key],
        }

    def get_object(self, *, Bucket: str, Key: str):
        del Bucket
        return {"Body": _FakeBody(self.objects[Key])}

    def delete_object(self, *, Bucket: str, Key: str) -> None:
        del Bucket
        self.objects.pop(Key, None)
        self.modified.pop(Key, None)


@pytest.fixture
def fake_s3(monkeypatch: pytest.MonkeyPatch) -> _FakeS3Client:
    client = _FakeS3Client()
    boto3 = types.ModuleType("boto3")
    boto3.client = lambda *args, **kwargs: client
    botocore = types.ModuleType("botocore")
    botocore_exceptions = types.ModuleType("botocore.exceptions")
    botocore_exceptions.ClientError = Exception
    monkeypatch.setitem(sys.modules, "boto3", boto3)
    monkeypatch.setitem(sys.modules, "botocore", botocore)
    monkeypatch.setitem(sys.modules, "botocore.exceptions", botocore_exceptions)
    return client


def test_s3_backup_store_lists_snapshot_files(fake_s3: _FakeS3Client) -> None:
    fake_s3.objects = {
        "snapshots/lodge-a.dump": b"a",
        "snapshots/nested/lodge-b.dump": b"b",
        "snapshots/readme.txt": b"c",
        "other/lodge-c.dump": b"d",
    }
    fake_s3.modified = {
        key: datetime(2026, 1, index + 1, tzinfo=timezone.utc)
        for index, key in enumerate(fake_s3.objects)
    }
    store = S3BackupStore(bucket="bucket", prefix="snapshots")

    backups = store.list()

    assert [backup.filename for backup in backups] == ["lodge-a.dump"]
    assert backups[0].size_bytes == 1


def test_s3_backup_store_uploads_with_kms_and_reads_local_copy(
    fake_s3: _FakeS3Client,
    tmp_path: Path,
) -> None:
    source = tmp_path / "backup.dump"
    source.write_bytes(b"PGDMP")
    store = S3BackupStore(
        bucket="bucket",
        prefix="snapshots",
        server_side_encryption="aws:kms",
        kms_key_id="kms-key",
    )

    info = store.save_file("lodge-20260101-030000.dump", source)

    assert info.filename == "lodge-20260101-030000.dump"
    assert fake_s3.objects["snapshots/lodge-20260101-030000.dump"] == b"PGDMP"
    assert fake_s3.upload_extra_args == {
        "ServerSideEncryption": "aws:kms",
        "SSEKMSKeyId": "kms-key",
    }
    assert store.read_bytes("lodge-20260101-030000.dump") == b"PGDMP"
    with store.local_path("lodge-20260101-030000.dump") as path:
        assert path.read_bytes() == b"PGDMP"


def test_s3_backup_store_requires_bucket(fake_s3: _FakeS3Client) -> None:
    del fake_s3

    with pytest.raises(BackupStorageError, match="BUCKET"):
        S3BackupStore(bucket="")


def test_s3_and_local_stores_stream_backups(fake_s3: _FakeS3Client, tmp_path: Path) -> None:
    fake_s3.objects = {"snapshots/lodge-a.dump": b"PGDMP-s3"}
    s3 = S3BackupStore(bucket="bucket", prefix="snapshots")
    assert b"".join(s3.open_stream("lodge-a.dump")) == b"PGDMP-s3"

    local = LocalBackupStore(str(tmp_path))
    (tmp_path / "lodge-b.dump").write_bytes(b"PGDMP-local")
    assert b"".join(local.open_stream("lodge-b.dump")) == b"PGDMP-local"
    with pytest.raises(FileNotFoundError):
        local.open_stream("lodge-missing.dump")
