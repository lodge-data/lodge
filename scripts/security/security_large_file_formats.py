"""Bounded structural validators; no model unpickling or input execution."""

import hashlib
import json
import math
import os
import stat
import struct
from pathlib import Path

MAX_EXPANDED = 24 * 1024**3
MAX_FILES = 20000
MAX_HEADER = 16 * 1024**2
DTYPES = {
    "BOOL": 1,
    "U8": 1,
    "I8": 1,
    "I16": 2,
    "U16": 2,
    "I32": 4,
    "U32": 4,
    "I64": 8,
    "U64": 8,
    "F16": 2,
    "BF16": 2,
    "F32": 4,
    "F64": 8,
    "F8_E4M3": 1,
    "F8_E5M2": 1,
    "F8_E4M3FN": 1,
}


def digest(path: Path) -> tuple[str, int]:
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        before = os.fstat(fd)
        if not stat.S_ISREG(before.st_mode):
            raise ValueError("Source is not a regular file")
        h = hashlib.sha256()
        total = 0
        while block := os.read(fd, 4 * 1024**2):
            h.update(block)
            total += len(block)
        after = os.fstat(fd)
        if (before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (
            after.st_size,
            after.st_mtime_ns,
            after.st_ctime_ns,
        ) or total != before.st_size:
            raise ValueError("Source changed during read")
        return h.hexdigest(), total
    finally:
        os.close(fd)


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON key")
        result[key] = value
    return result


def tensor_structure(path: Path) -> dict:
    size = path.stat().st_size
    with path.open("rb") as stream:
        prefix = stream.read(8)
        if len(prefix) != 8:
            raise ValueError("Missing tensor header")
        length = int.from_bytes(prefix, "little")
        if not 0 < length <= MAX_HEADER or length + 8 > size:
            raise ValueError("Invalid tensor header size")
        header = json.loads(stream.read(length), object_pairs_hook=unique_object)
    if not isinstance(header, dict) or not header:
        raise ValueError("Invalid tensor map")
    ranges = []
    for name, entry in header.items():
        if name == "__metadata__":
            if not isinstance(entry, dict) or not all(
                isinstance(k, str) and isinstance(v, str) for k, v in entry.items()
            ):
                raise ValueError("Invalid tensor metadata")
            continue
        if not isinstance(entry, dict) or set(entry) != {"dtype", "shape", "data_offsets"}:
            raise ValueError("Invalid tensor record")
        shape, offsets, dtype = entry["shape"], entry["data_offsets"], entry["dtype"]
        if not isinstance(dtype, str) or dtype not in DTYPES or not isinstance(shape, list):
            raise ValueError("Unsupported tensor dtype or shape")
        if len(shape) > 32 or any(type(n) is not int or not 0 <= n <= MAX_EXPANDED for n in shape):
            raise ValueError("Invalid tensor dimensions")
        if (
            not isinstance(offsets, list)
            or len(offsets) != 2
            or any(type(n) is not int for n in offsets)
        ):
            raise ValueError("Invalid tensor offsets")
        start, end = offsets
        if not 0 <= start <= end <= size - 8 - length:
            raise ValueError("Tensor range out of bounds")
        if end - start != math.prod(shape) * DTYPES[dtype]:
            raise ValueError("Tensor shape does not match bytes")
        ranges.append((start, end))
    cursor = 0
    for start, end in sorted(ranges):
        if start != cursor:
            raise ValueError("Tensor gaps or overlap")
        cursor = end
    if not ranges or cursor != size - 8 - length:
        raise ValueError("Unaccounted tensor payload")
    return {"tensor_count": len(ranges), "payload_bytes": cursor, "pickle_or_code_loading": False}


def media_structure(path: Path) -> dict:
    size = path.stat().st_size
    offset, boxes = 0, []
    with path.open("rb") as stream:
        while offset < size:
            if len(boxes) >= MAX_FILES:
                raise ValueError("Too many media boxes")
            stream.seek(offset)
            header = stream.read(8)
            if len(header) != 8:
                raise ValueError("Truncated media box")
            length, kind = struct.unpack(">I4s", header)
            minimum = 8
            if length == 1:
                extended = stream.read(8)
                if len(extended) != 8:
                    raise ValueError("Truncated extended media box")
                length = int.from_bytes(extended, "big")
                minimum = 16
            elif length == 0:
                length = size - offset
            if kind not in {b"ftyp", b"moov", b"mdat", b"free", b"wide", b"skip", b"uuid", b"meta"}:
                raise ValueError("Unexpected media box")
            if length < minimum or offset + length > size:
                raise ValueError("Media box out of bounds")
            boxes.append(kind.decode("ascii"))
            offset += length
    if boxes.count("moov") != 1 or "mdat" not in boxes:
        raise ValueError("Missing movie structure")
    return {"top_level_boxes": boxes, "accounted_bytes": offset}
