"""Refuse a transform result the server has no memory left to write.

A result is held in memory while it becomes a table. Past the container's
limit the kernel kills the process: the run leaves no error, and every chat
and job beside it dies too. A refusal names the cause, so whoever ran the
transform can split it.
"""

from __future__ import annotations

from typing import Any

from backend.core.middleware.memory_pressure import read_cgroup_memory
from backend.core.transforms.errors import TransformExecutionError

# Memory a build takes on top of its result, as a multiple of the result's size.
# A 1.58M-row, 13-column production build took 5.8 times.
_WRITE_COST = 5
# A small result always proceeds: it is not what fills the server.
_ALWAYS_ALLOWED_BYTES = 64 * 1024 * 1024
_MB = 1024 * 1024


def check_room_for_result(result: Any) -> None:
    size = int(result.nbytes)
    if size <= _ALWAYS_ALLOWED_BYTES:
        return
    memory = read_cgroup_memory()
    if memory is None:
        return
    needed, free = size * _WRITE_COST, memory.limit - memory.working_set
    if needed <= free:
        return
    raise TransformExecutionError(
        f"This result has {result.num_rows:,} rows and needs about {needed // _MB:,} MB of memory "
        f"to write, and the server has {max(0, free) // _MB:,} MB free. Nothing was written. "
        "Run it again when other work has finished, or build it in parts: select fewer columns, "
        "or split the rows into several transforms, for example one per year."
    )


__all__ = ["check_room_for_result"]
