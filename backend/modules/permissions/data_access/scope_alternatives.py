"""Compile alternative complete key sets into ordinary conjunctive tuple clauses."""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from typing import Protocol

_MAX_CLAUSES = 4096


class Budget(Protocol):
    def consume(self) -> None: ...


def alternative_clauses(
    alternatives: Iterable[frozenset[uuid.UUID]], budget: Budget
) -> frozenset[frozenset[uuid.UUID]]:
    """Accept one complete alternative without weakening any term within it.

    Tuple policies stay unchanged: distribute the alternatives into clauses of
    acceptable keys, removing redundant supersets. Exceeding the budget refuses
    the classification; it never returns a partial, more permissive condition.
    """
    options = (option for option in alternatives if option)
    first = next(options, None)
    if not first:
        return frozenset({frozenset()})
    clauses = {frozenset({key}) for key in first}
    if len(clauses) > _MAX_CLAUSES:
        raise ValueError("access alternatives exceed the classification budget")
    for option in options:
        if not option:
            continue
        combined: set[frozenset[uuid.UUID]] = set()
        for clause in clauses:
            for key in option:
                budget.consume()
                candidate = clause | {key}
                if any(existing <= candidate for existing in combined):
                    continue
                combined = {existing for existing in combined if not candidate < existing}
                combined.add(candidate)
                if len(combined) > _MAX_CLAUSES:
                    raise ValueError("access alternatives exceed the classification budget")
        clauses = combined
    return frozenset(clauses)
