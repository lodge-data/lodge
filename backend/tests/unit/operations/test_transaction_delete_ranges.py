"""Real Parquet deletion reads preserve locators without whole-object downloads."""

import uuid

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from backend.core.tables.transactions.change_rows import ChangeRows
from backend.modules.object_storage import LocalFilesystemBackend


@pytest.mark.parametrize("mode", ["plain", "encrypted", "legacy", "unsupported", "late_fallback"])
def test_delete_ranges_preserve_rows_and_account_physical_bytes(
    tmp_path, monkeypatch, mode, record_property
):
    objects = tmp_path / "objects"
    objects.mkdir()
    data = pa.table({"id": list(range(120)), "value": [str(i) + "x" * 40000 for i in range(120)]})
    pq.write_table(
        data, objects / "old", row_group_size=10, compression="NONE", use_dictionary=False
    )
    ranges, downloads = [], []

    class Measured(LocalFilesystemBackend):
        def download_range_to(self, key, destination, *, offset, length):
            ranges.append((offset, length))
            if mode == "unsupported" or (mode == "late_fallback" and len(ranges) == 4):
                ranges.pop()
                raise NotImplementedError("legacy transport")
            return super().download_range_to(key, destination, offset=offset, length=length)

        def download_to(self, key, destination):
            downloads.append(self.stored_size(key))
            return super().download_to(key, destination)

    backend = Measured(objects)
    if mode in {"encrypted", "legacy"}:
        from cryptography.fernet import Fernet

        from backend.modules.object_storage import EncryptingBackend
        from backend.modules.object_storage.cipher import ChunkedAesGcmCipher, FernetCipher

        payload = (objects / "old").read_bytes()
        key = Fernet.generate_key()
        raw = backend
        legacy = FernetCipher(key)
        backend = EncryptingBackend(
            raw, ChunkedAesGcmCipher(key, chunk_bytes=16384, legacy_cipher=legacy)
        )
        if mode == "legacy":
            raw.put("old", legacy.encrypt(payload))
        else:
            backend.put("old", payload)
    monkeypatch.setattr(
        "backend.core.tables.transactions.change_rows._get_backend", lambda: backend
    )
    root = tmp_path / "scratch"
    root.mkdir()
    checks = []
    rows = ChangeRows(root, None, 3, lambda: checks.append(True), 32 * 1024 * 1024)
    file_id, tx = uuid.uuid4(), uuid.uuid4()
    positions = [11, 17, 82]
    try:
        rows.arrow_schema = data.schema
        rows.db.executemany(
            "INSERT INTO pending VALUES (?,?)", [(str(file_id), p) for p in positions]
        )
        rows.deletes(tx, file_id, "old")
        batches = list(rows.iter_batches())
        assert [r for b in batches for r in b.rows] == data.take(pa.array(positions)).to_pylist()
        assert [loc for b in batches for loc in b.locators] == [(file_id, p) for p in positions]
        assert rows.deleted_rows == 3
        assert rows.decoded_data_rows == 12  # nine rows through position17 + three through82
        assert rows.downloaded_bytes == sum(n for _, n in ranges) + sum(downloads)
        assert checks
        record_property("downloaded_bytes", rows.downloaded_bytes)
        record_property("stored_bytes", (objects / "old").stat().st_size)
        record_property("decoded_rows", rows.decoded_data_rows)
        record_property("selected_rows", rows.deleted_rows)
        if mode in {"plain", "encrypted"}:
            assert not downloads and not rows.objects
            assert rows.downloaded_bytes < (objects / "old").stat().st_size // 3
        else:
            assert len(downloads) == 1
    finally:
        rows.close()


@pytest.mark.parametrize("failure", ["cancel", "corrupt"])
def test_delete_range_failures_propagate_before_selected_rows(tmp_path, monkeypatch, failure):
    from cryptography.fernet import Fernet

    from backend.modules.object_storage import EncryptingBackend, ObjectStorageError
    from backend.modules.object_storage.cipher import ChunkedAesGcmCipher

    raw = LocalFilesystemBackend(tmp_path / "objects")
    payload = pa.BufferOutputStream()
    data = pa.table({"id": list(range(40)), "value": ["x" * 40000] * 40})
    pq.write_table(data, payload, row_group_size=10, compression="NONE", use_dictionary=False)
    backend = EncryptingBackend(raw, ChunkedAesGcmCipher(Fernet.generate_key(), chunk_bytes=16384))
    backend.put("old", payload.getvalue().to_pybytes())
    if failure == "corrupt":
        encrypted = bytearray(raw.get("old"))
        encrypted[20 + 25 * (16384 + 20) + 25] ^= 1
        raw.put("old", bytes(encrypted))
    monkeypatch.setattr(
        "backend.core.tables.transactions.change_rows._get_backend", lambda: backend
    )
    root = tmp_path / "scratch"
    root.mkdir()

    def check():
        if failure == "cancel":
            raise RuntimeError("cancel requested")

    rows = ChangeRows(root, None, 3, check, 32 * 1024 * 1024)
    file_id = uuid.uuid4()
    try:
        rows.arrow_schema = data.schema
        rows.db.execute("INSERT INTO pending VALUES (?,?)", (str(file_id), 11))
        with pytest.raises(RuntimeError if failure == "cancel" else ObjectStorageError):
            rows.deletes(uuid.uuid4(), file_id, "old")
        assert rows.deleted_rows == 0
    finally:
        rows.close()


def test_large_range_request_uses_exact_offset_fallback_without_buffering():
    import io
    from types import SimpleNamespace

    from backend.core.tables.transactions.change_rows import _RangeFile

    def forbidden(*args):
        raise AssertionError("large range must use existing local-file path")

    with _RangeFile(
        SimpleNamespace(size=10**12, read=forbidden),
        lambda: io.BytesIO(b"0123456789"),
        lambda: None,
    ) as source:
        source.seek(3)
        assert source.read(10**11) == b"3456789"
        assert source.tell() == 10
    with pytest.raises(ValueError, match="closed"):
        source.read(1)
    with pytest.raises(ValueError, match="closed"):
        source.seek(0)


def test_short_parquet_range_is_rejected():
    import io
    from types import SimpleNamespace

    from backend.core.tables.transactions.change_rows import ChangeEvidenceUnavailable, _RangeFile

    with _RangeFile(
        SimpleNamespace(size=20, read=lambda offset, length: b"short"),
        lambda: io.BytesIO(),
        lambda: None,
    ) as source:
        with pytest.raises(ChangeEvidenceUnavailable, match="incomplete_parquet"):
            source.read(10)


def test_wide_parquet_column_falls_back_without_truncating_row(tmp_path, monkeypatch):
    backend = LocalFilesystemBackend(tmp_path / "objects")
    value = "wide" * (3 * 1024 * 1024)
    payload = pa.BufferOutputStream()
    data = pa.table({"id": [1], "value": [value]})
    pq.write_table(data, payload, compression="NONE", use_dictionary=False)
    backend.put("wide", payload.getvalue().to_pybytes())
    monkeypatch.setattr(
        "backend.core.tables.transactions.change_rows._get_backend", lambda: backend
    )
    root = tmp_path / "scratch"
    root.mkdir()
    rows = ChangeRows(root, None, 10, lambda: None, 64 * 1024 * 1024)
    file_id = uuid.uuid4()
    try:
        rows.arrow_schema = data.schema
        rows.db.execute("INSERT INTO pending VALUES (?,?)", (str(file_id), 0))
        rows.deletes(uuid.uuid4(), file_id, "wide")
        assert "wide" in rows.objects
        assert [r for b in rows.iter_batches() for r in b.rows] == [{"id": 1, "value": value}]
        assert rows.decoded_data_rows == rows.deleted_rows == 1
        assert rows.downloaded_bytes >= backend.stored_size("wide")
    finally:
        rows.close()


@pytest.mark.parametrize("first_pending", [False, True])
def test_repeated_vector_binding_validates_count_without_restaging_seen_positions(
    tmp_path, monkeypatch, first_pending
):
    from backend.core.tables.transactions.change_rows import ChangeEvidenceUnavailable

    backend = LocalFilesystemBackend(tmp_path / "objects")
    sink = pa.BufferOutputStream()
    pq.write_table(pa.table({"file_id": [str(uuid.uuid4())], "pos": [0]}), sink)
    backend.put("vector", sink.getvalue().to_pybytes())
    monkeypatch.setattr(
        "backend.core.tables.transactions.change_rows._get_backend", lambda: backend
    )
    root = tmp_path / "scratch"
    root.mkdir()
    rows = ChangeRows(root, None, 10, lambda: None, 1024 * 1024)
    try:
        rows.add_vector("vector", pending=first_pending, row_count=1)
        before = rows.downloaded_bytes
        rows.add_vector("vector", pending=True, row_count=1)
        assert rows.downloaded_bytes == before
        assert rows.db.execute("SELECT count(*) FROM seen").fetchone()[0] == 1
        # The original INSERT OR IGNORE into seen also never turned an
        # already observed baseline deletion into a new pending before-image.
        assert rows.db.execute("SELECT count(*) FROM pending").fetchone()[0] == int(first_pending)
        with pytest.raises(ChangeEvidenceUnavailable, match="delete_vector_row_count_mismatch"):
            rows.add_vector("vector", pending=True, row_count=2)
    finally:
        rows.close()
