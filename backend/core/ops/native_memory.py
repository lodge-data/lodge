"""Return freed native allocator pages to the kernel."""

from __future__ import annotations

import ctypes
import sys
from typing import Any


def _glibc_malloc_trim() -> Any:
    """Resolve glibc's ``malloc_trim`` once; None off glibc (musl, macOS)."""

    try:
        trim = ctypes.CDLL("libc.so.6").malloc_trim
    except (AttributeError, OSError):
        return None
    trim.argtypes = [ctypes.c_size_t]
    trim.restype = ctypes.c_int
    return trim


_MALLOC_TRIM = _glibc_malloc_trim()


def release_native_memory() -> None:
    """Hand freed Arrow-pool and glibc arena pages back so RSS reflects live memory."""

    arrow = sys.modules.get("pyarrow")
    if arrow is not None:
        arrow.default_memory_pool().release_unused()
    if _MALLOC_TRIM is not None:
        _MALLOC_TRIM(0)


__all__ = ["release_native_memory"]
