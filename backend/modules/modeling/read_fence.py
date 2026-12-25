"""Reuse locked reads inside one model read fence.

A fence verifies one saved run or version and holds its table heads' locks
until it ends, so repeating a read inside it cannot observe anything new. The
memo lives on the fence's session and never spans two fences. Never wrap a
fenced read in a savepoint the fence may roll back: that would release the
lock while its result stays memoized.
"""

import copy
from collections.abc import Callable, Hashable
from typing import TypeVar

from sqlmodel import Session

T = TypeVar("T")
_MEMO = "lodge.model_read_fence"


def begin_fenced_reads(session: Session) -> None:
    """Mark ``session`` as one read fence's session; call once, right after creating it."""
    session.info[_MEMO] = {}


def table_head_key(table) -> tuple:
    """The one key for ``selection_head(session, table, (), operation="read")``."""
    return ("head", table.id, "read", ())


def fenced(session: Session, key: Hashable, read: Callable[[], T]) -> T:
    """This fence's earlier result for ``key``, or a fresh read outside a fence.

    Callers get a copy, so changing a result never changes a later caller's.
    """
    memo = session.info.get(_MEMO)
    if memo is None:
        return read()
    if key not in memo:
        memo[key] = read()
    return copy.deepcopy(memo[key])
