"""Stable connector paths for tables derived from files."""

from hashlib import sha256


def table_source_path(source_id: str, suffix: str | None) -> str:
    if not suffix:
        return source_id
    combined = f"{source_id}#{suffix}"
    if len(combined) <= 2048:
        return combined
    digest = sha256(combined.encode("utf-8")).hexdigest()[:12]
    available = 2048 - len(digest) - 2
    suffix_part = suffix[: min(len(suffix), max(1, available // 2))]
    source_part = source_id[: max(1, available - len(suffix_part))]
    if len(source_part) + len(suffix_part) > available:
        suffix_part = suffix_part[: available - len(source_part)]
    return f"{source_part}#{suffix_part}#{digest}"
