"""Keep purge DDL-free bulk statements under Postgres's statement timeout.

A purge deletes everything one mapping produced. For a mapping over a few
thousand rows with dozens of properties that is hundreds of thousands of
contribution and observation rows, and issuing it as one ``DELETE ... WHERE id
= ANY($1)`` puts the whole set in a single statement.

``statement_timeout`` applies per statement, so past some size that statement
is cancelled -- and because the purge runs in one transaction, the cancellation
rolls back everything it had done. The next attempt starts from zero and
cancels at the same place, so a set that is too large is not slow to purge, it
is *impossible* to purge: retrying cannot help, and the mapping stays wedged
with its outputs live.

Batching the id list fixes it at the level the timeout actually operates on.
The surrounding transaction is untouched, so the purge stays all-or-nothing.
"""

from __future__ import annotations

import uuid
from typing import Iterator, Sequence

#: Ids per statement. Large enough that a purge is still a handful of
#: round-trips rather than thousands, small enough that one statement stays
#: far inside any sane ``statement_timeout``.
PURGE_ID_BATCH = 5_000


def id_batches(
    row_ids: Sequence[uuid.UUID] | set[uuid.UUID],
    *,
    size: int = PURGE_ID_BATCH,
) -> Iterator[list[uuid.UUID]]:
    """Yield *row_ids* in chunks of at most *size*.

    Sorted so a batch's contents do not depend on set iteration order: two
    runs over the same ids touch rows in the same sequence, which makes a
    partial failure reproducible instead of arbitrary.
    """
    if size < 1:
        raise ValueError("batch size must be at least 1")
    ordered = sorted(row_ids)
    for start in range(0, len(ordered), size):
        yield ordered[start : start + size]
