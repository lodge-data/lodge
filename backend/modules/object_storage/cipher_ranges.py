"""Authenticated ranges for the canonical chunked AES envelope.

The authenticated terminal counter and final record establish the logical size.
Requested records authenticate their object key, header, position and length.
Noncanonical short-read layouts and legacy envelopes use the full decryptor.
"""

from __future__ import annotations

from collections import OrderedDict
from hashlib import sha256

from backend.modules.object_storage.base import validate_byte_range
from backend.modules.object_storage.cipher import (
    _AES_HEADER,
    _AES_MAGIC,
    _AES_MAX_CHUNK_BYTES,
    ChunkedAesGcmCipher,
    DecryptionError,
    _chunk_aad,
)
from backend.modules.object_storage.range_reader import RangeReader

# Plaintext block cache budget per reader. Parquet is a random-access format:
# a projected read walks each column chunk of each row group, so it revisits
# blocks in an order that has nothing to do with file offset. A two-block
# window evicted the block the next read wanted, and every miss re-fetched AND
# re-decrypted a whole chunk -- measured at 17.3x read amplification (643 MB of
# transfer for a 37 MB file, 69 s) against 1.0x and 4.6 s once the working set
# fits. The cache never exceeds the object itself, so a small file costs its
# own size and nothing more.
_DEFAULT_CACHE_BYTES = 64 * 1024 * 1024


class AuthenticatedRangeReader:
    def __init__(
        self,
        raw: RangeReader,
        cipher: ChunkedAesGcmCipher,
        key: str,
        *,
        cache_bytes: int = _DEFAULT_CACHE_BYTES,
    ) -> None:
        self.raw = raw
        self.cipher = cipher
        self.context = sha256(key.encode("utf-8")).digest()
        self.cache: OrderedDict[int, bytes] = OrderedDict()
        self.cache_bytes = cache_bytes
        self._size: int | None = None

    @property
    def downloaded_bytes(self) -> int:
        return self.raw.downloaded_bytes

    @property
    def size(self) -> int:
        if self._size is None:
            self._initialize()
        assert self._size is not None
        return self._size

    def _initialize(self) -> None:
        if self.raw.size < 40:
            raise NotImplementedError("envelope requires full decryption")
        self.header = self.raw.read(0, 20)
        magic, self.chunk_bytes, self.nonce = _AES_HEADER.unpack(self.header)
        if magic != _AES_MAGIC or not 1 <= self.chunk_bytes <= _AES_MAX_CHUNK_BYTES:
            raise NotImplementedError("envelope requires full decryption")
        data_bytes = self.raw.size - 40
        self.count = (data_bytes + self.chunk_bytes + 19) // (self.chunk_bytes + 20)
        self.last = (
            data_bytes - (self.count - 1) * (self.chunk_bytes + 20) - 20 if self.count else 0
        )
        if self.count >= 2**32 or (self.count and not 1 <= self.last <= self.chunk_bytes):
            raise NotImplementedError("noncanonical envelope requires full decryption")
        # The last record ends where the terminal record begins, so one read
        # authenticates both. Every media seek opens a new reader, and each
        # storage read is a metered round trip.
        tail_bytes = self.last + 40 if self.count else 20
        tail = self.raw.read(self.raw.size - tail_bytes, tail_bytes)
        self._decrypt(tail[-20:], self.count, 0)
        if self.count:
            self._remember(self.count - 1, self._decrypt(tail[:-20], self.count - 1, self.last))
        self._size = (self.count - 1) * self.chunk_bytes + self.last if self.count else 0

    def _decrypt(self, record: bytes, counter: int, length: int) -> bytes:
        if len(record) != length + 20 or int.from_bytes(record[:4], "big") != length:
            raise NotImplementedError("noncanonical envelope requires full decryption")
        try:
            return self.cipher._aesgcm.decrypt(
                self.nonce + counter.to_bytes(4, "big"),
                record[4:],
                _chunk_aad(self.header, self.context, counter, length),
            )
        except self.cipher._invalid_tag_cls as exc:
            # A valid envelope may contain short intermediate source reads.
            # The full decryptor distinguishes those from corruption/wrong keys.
            raise NotImplementedError("envelope requires full authentication") from exc

    def _remember(self, number: int, plaintext: bytes) -> bytes:
        self.cache[number] = plaintext
        limit = max(1, self.cache_bytes // max(self.chunk_bytes, 1))
        while len(self.cache) > limit:
            self.cache.popitem(last=False)
        return plaintext

    def _fetch_run(self, first: int, last: int) -> dict[int, bytes]:
        """Fetch and authenticate consecutive records with one storage read.

        Records are contiguous in the envelope, so a range spanning several
        uncached blocks costs one metered round trip instead of one per block.
        """
        start = 20 + first * (self.chunk_bytes + 20)
        lengths = [
            self.last if number == self.count - 1 else self.chunk_bytes
            for number in range(first, last + 1)
        ]
        span = self.raw.read(start, sum(lengths) + 20 * len(lengths))
        blocks: dict[int, bytes] = {}
        position = 0
        for number, length in zip(range(first, last + 1), lengths, strict=True):
            record = span[position : position + length + 20]
            blocks[number] = self._remember(number, self._decrypt(record, number, length))
            position += length + 20
        return blocks

    def read(self, offset: int, length: int) -> bytes:
        validate_byte_range(offset, length)
        if offset + length > self.size:
            raise DecryptionError("byte range exceeds plaintext size")
        if not length:
            return b""
        first = offset // self.chunk_bytes
        last = (offset + length - 1) // self.chunk_bytes
        # Blocks this read needs, held here so a cache budget smaller than the
        # range cannot evict a block before it is copied out.
        blocks: dict[int, bytes] = {}
        missing_from: int | None = None
        for number in range(first, last + 2):
            cached = self.cache.get(number) if number <= last else None
            if cached is not None:
                self.cache.move_to_end(number)
                blocks[number] = cached
            if (cached is not None or number > last) and missing_from is not None:
                blocks.update(self._fetch_run(missing_from, number - 1))
                missing_from = None
            elif cached is None and number <= last and missing_from is None:
                missing_from = number
        result = bytearray()
        for number in range(first, last + 1):
            block = blocks[number]
            begin = offset - number * self.chunk_bytes if number == first else 0
            end = min(len(block), offset + length - number * self.chunk_bytes)
            result.extend(block[begin:end])
        return bytes(result)
