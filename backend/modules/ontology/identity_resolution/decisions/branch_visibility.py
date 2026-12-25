"""Which branch rows an identity-resolution read may see.

Two rules apply to ``entity_resolution_decisions``, twelve lines apart in the
same module, and telling them apart used to depend on reading a comment:

* A *settled* pair is inherited. A branch is a checkout of Main, so a decision
  Main has already made is a fact here too. Reading these exactly is what made
  every branch re-adjudicate Main's whole frontier, and what let a branch merge
  a pair a human had protected on Main.
* *Cycle-owned* work is not inherited. An open review proposal belongs to the
  cycle that raised it, and a cycle belongs to one branch; inheriting Main's
  would adopt proposals nobody made in this checkout.

Both helpers must be called while the SQL is being built, never stored in a
module-level f-string: they read the ambient branch scope at build time, so a
constant freezes to whatever scope was pinned at import (none) and the query
silently becomes Main-only forever.
"""

from __future__ import annotations

from backend.core.ontology.branch_scope import (
    branch_overlay_predicate_sql,
    exact_branch_predicate_sql,
)

_BRANCH_COLUMN = "project_branch_id"
_DECISIONS = "entity_resolution_decisions"


def settled_decision_branch_sql(alias: str) -> str:
    """Main overlaid: a pair Main settled is settled for this branch too."""

    return branch_overlay_predicate_sql(alias, column=_BRANCH_COLUMN, table=_DECISIONS)


def cycle_owned_branch_sql(alias: str) -> str:
    """Exact: work owned by this checkout's own cycle, never inherited."""

    return exact_branch_predicate_sql(alias, column=_BRANCH_COLUMN, table=_DECISIONS)


__all__ = ["cycle_owned_branch_sql", "settled_decision_branch_sql"]
