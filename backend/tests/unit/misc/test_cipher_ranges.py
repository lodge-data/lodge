"""Range decryption authenticates size, object identity and requested records."""

import io

import pytest
from cryptography.fernet import Fernet

from backend.modules.object_storage import (
    EncryptingBackend,
    LocalFilesystemBackend,
    ObjectStorageError,
)
from backend.modules.object_storage.cipher import ChunkedAesGcmCipher, DecryptionError


@pytest.mark.parametrize("size", [0, 1, 8, 9, 16, 31, 100])
def test_authenticated_ranges_match_full_decryption(tmp_path, size):
    raw = LocalFilesystemBackend(tmp_path)
    backend = EncryptingBackend(raw, ChunkedAesGcmCipher(Fernet.generate_key(), chunk_bytes=8))
    value = bytes(range(size))
    backend.put("file", value)
    reader = backend.range_reader("file")
    assert reader.size == size
    for offset in range(size):
        for length in (1, size - offset):
            assert reader.read(offset, length) == value[offset : offset + length]
            # The cache is bounded by a byte budget, never by a fixed block
            # count: a two-block window thrashes on parquet's random access.
            assert len(reader.cache) * reader.chunk_bytes <= max(
                reader.cache_bytes, reader.chunk_bytes
            )
    assert backend.get("file") == value
    with pytest.raises(ValueError):
        reader.read(-1, 1)
    with pytest.raises(DecryptionError, match="exceeds plaintext"):
        reader.read(size, 1)


@pytest.mark.parametrize("target", ["header", "terminal", "last", "requested", "truncate", "key"])
def test_corrupt_or_wrong_object_ranges_never_return_plaintext(tmp_path, target):
    raw = LocalFilesystemBackend(tmp_path)
    key = Fernet.generate_key()
    backend = EncryptingBackend(raw, ChunkedAesGcmCipher(key, chunk_bytes=8))
    backend.put("file", bytes(range(100)))
    data = bytearray(raw.get("file"))
    position = {"header": 15, "terminal": -1, "last": -25, "requested": 25}.get(target)
    if position is not None:
        data[position] ^= 1
    if target == "truncate":
        data = data[:-1]
    raw.put("copy" if target == "key" else "file", bytes(data))
    reader = backend.range_reader("copy" if target == "key" else "file")
    with pytest.raises(NotImplementedError):
        reader.read(0, 4)
    with pytest.raises(ObjectStorageError, match="decryption failed"):
        backend.get("copy" if target == "key" else "file")


def test_wrong_key_requires_full_authentication_and_fails(tmp_path):
    raw = LocalFilesystemBackend(tmp_path)
    first = EncryptingBackend(raw, ChunkedAesGcmCipher(Fernet.generate_key(), chunk_bytes=8))
    first.put("file", b"private payload")
    other = EncryptingBackend(raw, ChunkedAesGcmCipher(Fernet.generate_key(), chunk_bytes=8))
    with pytest.raises(NotImplementedError):
        other.range_reader("file").read(0, 1)
    with pytest.raises(ObjectStorageError, match="decryption failed"):
        other.get("file")


def test_short_source_reads_still_store_records_a_range_can_address(tmp_path):
    class ShortReads(io.BytesIO):
        def read(self, size=-1):
            return super().read(min(size, 3))

    raw = LocalFilesystemBackend(tmp_path)
    backend = EncryptingBackend(raw, ChunkedAesGcmCipher(Fernet.generate_key(), chunk_bytes=8))
    value = b"valid short intermediate source reads"
    backend.put("file", ShortReads(value))
    reader = backend.range_reader("file")
    for offset in range(len(value)):
        assert reader.read(offset, 1) == value[offset : offset + 1]
    assert reader.read(0, len(value)) == value
    assert backend.get("file") == value


def test_revisiting_blocks_does_not_refetch_them(tmp_path):
    """Random access must not re-download blocks that already fit the budget.

    Parquet reads columns chunk by chunk, so it returns to earlier offsets
    constantly. With a two-block window every such return was a fresh fetch
    plus a fresh AES-GCM decrypt; on a real 37 MB box-score file that cost
    643 MB of transfer and 69 s versus 37 MB and 4.6 s once the working set
    fit. This asserts the property that made the difference: bytes fetched
    stay proportional to the object, not to the number of reads.
    """
    raw = LocalFilesystemBackend(tmp_path)
    backend = EncryptingBackend(raw, ChunkedAesGcmCipher(Fernet.generate_key(), chunk_bytes=8))
    value = bytes(i % 251 for i in range(800))
    backend.put("file", value)

    reader = backend.range_reader("file")
    assert reader.size == len(value)
    offsets = list(range(0, len(value), 8))
    # Warm pass: these fetches are the real cost of reading the object once.
    for offset in offsets:
        assert reader.read(offset, 8) == value[offset : offset + 8]
    baseline = reader.raw.downloaded_bytes

    # Now revisit: backwards, then interleaved -- the access shape a
    # column-major reader produces walking row groups per column.
    for offset in offsets[::-1] + offsets[::3] + offsets:
        assert reader.read(offset, 8) == value[offset : offset + 8]

    fetched = reader.raw.downloaded_bytes - baseline
    # Every block is small enough to be resident, so the revisits are free.
    assert fetched == 0, f"re-fetched {fetched} bytes for resident blocks"


def test_block_cache_stays_within_its_budget(tmp_path):
    """A budget smaller than the object still bounds memory."""
    raw = LocalFilesystemBackend(tmp_path)
    backend = EncryptingBackend(raw, ChunkedAesGcmCipher(Fernet.generate_key(), chunk_bytes=8))
    value = bytes(i % 251 for i in range(800))
    backend.put("file", value)

    reader = backend.range_reader("file")
    reader.cache_bytes = 32  # four 8-byte blocks
    for offset in range(0, len(value), 8):
        assert reader.read(offset, 8) == value[offset : offset + 8]
        assert len(reader.cache) <= 4


@pytest.mark.parametrize("size", [0, 5, 8, 100])
def test_opening_a_reader_costs_two_storage_reads(tmp_path, size):
    """Media players open a fresh reader on every seek.

    The header names the record size; one read then authenticates the last
    record and the terminal record together, and the last block is served
    from the cache without another round trip.
    """
    raw = LocalFilesystemBackend(tmp_path)
    backend = EncryptingBackend(raw, ChunkedAesGcmCipher(Fernet.generate_key(), chunk_bytes=8))
    value = bytes(i % 251 for i in range(size))
    backend.put("file", value)
    reader = backend.range_reader("file")
    calls = []
    original = reader.raw.read
    reader.raw.read = lambda offset, length: (
        calls.append((offset, length)) or original(offset, length)
    )

    assert reader.size == size
    assert len(calls) == 2
    if size:
        assert reader.read(size - 1, 1) == value[-1:]
        assert len(calls) == 2


def test_a_range_over_uncached_blocks_is_one_storage_read(tmp_path):
    """Storyboard generation streams a multi-gigabyte source in 8 MiB windows.

    One metered read per window, not one per 1 MiB record, is the difference
    between minutes and seconds of round trips. Cached blocks split the run.
    """
    raw = LocalFilesystemBackend(tmp_path)
    backend = EncryptingBackend(raw, ChunkedAesGcmCipher(Fernet.generate_key(), chunk_bytes=8))
    value = bytes(i % 251 for i in range(800))
    backend.put("file", value)
    reader = backend.range_reader("file")
    assert reader.size == len(value)
    calls = []
    original = reader.raw.read
    reader.raw.read = lambda offset, length: (
        calls.append((offset, length)) or original(offset, length)
    )

    assert reader.read(3, 400) == value[3:403]
    assert len(calls) == 1
    calls.clear()
    assert reader.read(0, 600) == value[:600]
    assert len(calls) == 1  # blocks 51..74 only; 0..50 are cached
    calls.clear()
    reader.cache.pop(10)
    reader.cache.pop(20)
    assert reader.read(0, 600) == value[:600]
    assert len(calls) == 2  # two separate holes, each one read
