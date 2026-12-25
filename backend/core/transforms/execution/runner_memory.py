"""How much address space a Python transform runner subprocess gets.

The runner's RLIMIT_AS scales with the decoded size of the inputs it stages,
from a measured import baseline, up to ``transform_runner_max_memory_mb``.
"""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

# Address space the runner needs before it has loaded a single input row:
# CPython plus pandas/pyarrow/numpy. RLIMIT_AS bounds VIRTUAL address space and
# those libraries reserve far more than they touch, so this floor sits well
# above their resident footprint. Measured in the API image: a 0.5 MB table
# already fails at RLIMIT_AS=768 MB and succeeds at 1024 MB, so the import
# baseline alone is most of a gigabyte. This is why the old flat 1024 MB cap
# left essentially nothing for the data itself.
_RUNNER_BASELINE_MB = 1024
# Multiplier on the staged inputs' decoded size. ``pd.read_parquet`` holds the
# Arrow table and the pandas copy at once, text becomes Python str objects with
# per-object overhead, and user code then makes its own copies.
#
# Calibrated against the real shape that broke: a 250 MB table of fetched web
# pages, in the API image, needed 2560 MB to survive ``pd.read_parquet`` plus a
# trivial column operation (1024/1536/2048 MB all failed). 8x over the 1024 MB
# baseline gives 3024 MB for that table -- past the measured floor, with room
# for user code that does more than the probe did.
_RUNNER_INPUT_MEMORY_FACTOR = 8
# Working room above the baseline however small the inputs: input size says
# nothing about what the code builds. Address space, not reserved RAM.
_RUNNER_WORKING_FLOOR_MB = 1024


def runner_memory_mb_for_inputs(uncompressed_bytes: int, *, requested_mb: int) -> int:
    """Address-space limit for a runner subprocess handling these inputs.

    A flat cap is wrong in both directions: it starves a transform over
    document-sized rows (a 250 MB table of fetched web pages needs more than
    1 GB to survive ``pd.read_parquet``, and failed there before this existed)
    while handing a transform over a few thousand integers the same GB.

    Scales from the inputs' decoded size, never returns less than the caller
    asked for, and is bounded by ``transform_runner_max_memory_mb`` so one run
    cannot claim a shared host.
    """
    from backend.config import settings

    # ``requested_mb`` is an internal constant at every call site, never
    # caller- or tenant-supplied. The ceiling therefore bounds the part that
    # scales with data; it is deliberately not allowed to shrink an explicit
    # internal request below what that caller asked for. Keep it that way: if
    # ``requested_mb`` ever becomes externally influenced, this needs to become
    # a hard clamp instead.
    ceiling = max(int(settings.transform_runner_max_memory_mb), requested_mb)
    needed = _RUNNER_BASELINE_MB + max(
        _RUNNER_WORKING_FLOOR_MB,
        _RUNNER_INPUT_MEMORY_FACTOR * uncompressed_bytes // (1024 * 1024),
    )
    if needed > ceiling:
        # Say so rather than silently under-provisioning: the run will most
        # likely die inside the input loader, and "ArrowMemoryError" on its own
        # gives an operator nothing to act on.
        logger.warning(
            "transform runner wants %d MB for %d staged bytes but is capped at "
            "%d MB by transform_runner_max_memory_mb; the run may fail during "
            "input load. Raise LODGE_TRANSFORM_RUNNER_MAX_MEMORY_MB if the host "
            "has headroom.",
            needed,
            uncompressed_bytes,
            ceiling,
        )
    return max(requested_mb, min(int(needed), ceiling))
