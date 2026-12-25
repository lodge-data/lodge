"""Parquet footer acquisition retains the exact physical Arrow schema."""

from datetime import datetime, timezone
from decimal import Decimal
from hashlib import sha256

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from backend.core.tables.transactions.change_rows import ChangeEvidenceUnavailable, ChangeRows
from backend.modules.object_storage import LocalFilesystemBackend
from backend.modules.object_storage import cipher as cipher_module


@pytest.mark.parametrize("encrypted", [False, True])
def test_footer_schema_is_exact_without_full_download(tmp_path, monkeypatch, encrypted):
    schema = pa.schema(
        [
            pa.field("id", pa.int64(), nullable=False, metadata={b"identity": b"key"}),
            pa.field("money", pa.decimal128(24, 6)),
            pa.field("event", pa.timestamp("ns", tz="America/Chicago")),
            pa.field(
                "nested", pa.struct([pa.field("tags", pa.list_(pa.field("element", pa.string())))])
            ),
            pa.field("nothing", pa.null()),
            pa.field("payload", pa.string()),
        ],
        metadata={b"lineage": b"full\x00metadata"},
    )
    data = pa.Table.from_pylist(
        [
            {
                "id": i,
                "money": Decimal("123456789123456.123456"),
                "event": datetime(2025, 1, 1, tzinfo=timezone.utc),
                "nested": {"tags": ["one", "two"]},
                "nothing": None,
                "payload": "x" * 200000,
            }
            for i in range(3)
        ],
        schema=schema,
    )
    objects = tmp_path / "objects"
    objects.mkdir()
    pq.write_table(data, objects / "data", compression="NONE", use_dictionary=False)
    ranges = []

    class RangeOnly(LocalFilesystemBackend):
        def download_to(self, *args, **kwargs):
            raise AssertionError("unchanged data pages must not be downloaded for schema")

        def download_range_to(self, key, destination, *, offset, length):
            ranges.append((offset, length))
            return super().download_range_to(key, destination, offset=offset, length=length)

    expected = pq.ParquetFile(objects / "data").schema_arrow
    backend = RangeOnly(objects)
    if encrypted:
        from cryptography.fernet import Fernet

        from backend.modules.object_storage import EncryptingBackend
        from backend.modules.object_storage.cipher import ChunkedAesGcmCipher

        payload = (objects / "data").read_bytes()
        backend = EncryptingBackend(
            backend, ChunkedAesGcmCipher(Fernet.generate_key(), chunk_bytes=16384)
        )
        backend.put("data", payload)
    monkeypatch.setattr(
        "backend.core.tables.transactions.change_rows._get_backend", lambda: backend
    )
    root = tmp_path / "scratch"
    root.mkdir()
    rows = ChangeRows(root, None, 100, lambda: None, 16 * 1024 * 1024)
    try:
        actual = rows.parquet_schema("data")
        assert actual.equals(expected, check_metadata=True)
        assert actual.equals(schema, check_metadata=True)
        assert rows.downloaded_bytes == sum(length for _, length in ranges)
        assert rows.downloaded_bytes < (objects / "data").stat().st_size // 10
        assert (
            # Encrypted: header, last record with the terminal one, first record.
            len(ranges) == 3 and rows.decoded_data_rows == 0 and not rows.objects
        )
    finally:
        rows.close()


@pytest.mark.parametrize(
    "bad", [b"short", b"PAR1payload" + (999999).to_bytes(4, "little") + b"PAR1"]
)
def test_invalid_footer_does_not_request_an_unbounded_range(tmp_path, monkeypatch, bad):
    objects = tmp_path / "objects"
    backend = LocalFilesystemBackend(objects)
    backend.put("bad", bad)
    monkeypatch.setattr(
        "backend.core.tables.transactions.change_rows._get_backend", lambda: backend
    )
    root = tmp_path / "scratch"
    root.mkdir()
    rows = ChangeRows(root, None, 100, lambda: None, 1024 * 1024)
    try:
        with pytest.raises(ChangeEvidenceUnavailable):
            rows.parquet_schema("bad")
        assert rows.downloaded_bytes <= 8
    finally:
        rows.close()


def _short_record_envelope(cipher, payload, key, record_bytes=17):
    """An envelope whose records are shorter than its header says.

    The writer once emitted one record per source read; stored objects keep that
    layout.
    """
    nonce = b"\x01" * 8
    header = cipher_module._AES_HEADER.pack(cipher_module._AES_MAGIC, cipher._chunk_bytes, nonce)
    context = sha256(key.encode()).digest()
    records = [payload[i : i + record_bytes] for i in range(0, len(payload), record_bytes)]
    out = header
    for counter, record in enumerate([*records, b""]):
        out += cipher_module._AES_LENGTH.pack(len(record)) + cipher._aesgcm.encrypt(
            nonce + counter.to_bytes(4, "big"),
            record,
            cipher_module._chunk_aad(header, context, counter, len(record)),
        )
    return out


@pytest.mark.parametrize("layout", ["fernet", "legacy", "short_chunks"])
def test_encrypted_schema_falls_back_through_decryption(tmp_path, monkeypatch, layout):
    from cryptography.fernet import Fernet

    from backend.modules.object_storage import EncryptingBackend, FernetCipher

    schema = pa.schema([pa.field("amount", pa.decimal128(18, 4))], metadata={b"audit": b"exact"})
    output = pa.BufferOutputStream()
    pq.write_table(pa.Table.from_pylist([{"amount": Decimal("1.2345")}], schema=schema), output)
    payload = output.getvalue().to_pybytes()
    from backend.modules.object_storage.cipher import ChunkedAesGcmCipher

    key = Fernet.generate_key()
    raw = LocalFilesystemBackend(tmp_path / "objects")
    legacy = FernetCipher(key)
    cipher = (
        legacy
        if layout == "fernet"
        else ChunkedAesGcmCipher(key, chunk_bytes=64, legacy_cipher=legacy)
    )
    backend = EncryptingBackend(raw, cipher)
    if layout == "legacy":
        raw.put("data", legacy.encrypt(payload))
    elif layout == "short_chunks":
        raw.put("data", _short_record_envelope(cipher, payload, "data"))
    else:
        backend.put("data", payload)
    monkeypatch.setattr(
        "backend.core.tables.transactions.change_rows._get_backend", lambda: backend
    )
    root = tmp_path / "scratch"
    root.mkdir()
    rows = ChangeRows(root, None, 100, lambda: None, 16 * 1024 * 1024)
    try:
        assert rows.parquet_schema("data").equals(schema, check_metadata=True)
        assert rows.downloaded_bytes >= backend.stored_size("data")
        if layout == "fernet":
            assert rows.downloaded_bytes == backend.stored_size("data")
        else:
            assert rows.downloaded_bytes > backend.stored_size("data")
        assert list(rows.objects) == ["data"]
    finally:
        rows.close()


def test_schema_range_checks_cancellation_before_fetching_metadata(tmp_path, monkeypatch):
    backend = LocalFilesystemBackend(tmp_path / "objects")
    output = pa.BufferOutputStream()
    pq.write_table(pa.table({"id": [1]}), output)
    backend.put("data", output.getvalue().to_pybytes())
    monkeypatch.setattr(
        "backend.core.tables.transactions.change_rows._get_backend", lambda: backend
    )
    root = tmp_path / "scratch"
    root.mkdir()
    calls = 0

    def check():
        nonlocal calls
        calls += 1
        if calls == 2:
            raise RuntimeError("cancelled")

    rows = ChangeRows(root, None, 100, check, 16 * 1024 * 1024)
    try:
        with pytest.raises(RuntimeError, match="cancelled"):
            rows.parquet_schema("data")
        assert rows.downloaded_bytes == 8
    finally:
        rows.close()


def test_repeated_schema_reads_account_for_distinct_footer_files(tmp_path, monkeypatch):
    backend = LocalFilesystemBackend(tmp_path / "objects")
    for key, table in [("one", pa.table({"id": [1]})), ("two", pa.table({"name": ["two"]}))]:
        output = pa.BufferOutputStream()
        pq.write_table(table, output)
        backend.put(key, output.getvalue().to_pybytes())
    monkeypatch.setattr(
        "backend.core.tables.transactions.change_rows._get_backend", lambda: backend
    )
    root = tmp_path / "scratch"
    root.mkdir()
    rows = ChangeRows(root, None, 100, lambda: None, 16 * 1024 * 1024)
    try:
        assert rows.parquet_schema("one").names == ["id"]
        assert rows.parquet_schema("two").names == ["name"]
        assert rows.parquet_schema("one").names == ["id"]
        footers = list(root.glob("schema-footer-*.parquet"))
        assert len(footers) == 3
        assert rows._completed_bytes == sum(path.stat().st_size for path in footers)
    finally:
        rows.close()
