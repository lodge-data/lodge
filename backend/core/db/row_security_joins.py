"""Read a row-security table by a computed key without losing its primary key.

PostgreSQL applies a table's row-security quals before any qual it cannot
prove leakproof, and it treats ``COALESCE`` as possibly leaky. So joining a
protected table on ``id = COALESCE(a, b)`` can never become an index condition
under ``lodge_app``: it is checked as a join filter against every visible row,
a sequential scan per outer row. The owner role bypasses row security, so the
same statement looks instant in a migration-role ``EXPLAIN`` and takes hours
in a worker, holding the project access lock throughout.

Computing the key in its own ``OFFSET 0`` subquery first turns the join into a
plain column equality, which is leakproof and stays an index condition.
``OFFSET 0`` keeps the planner from flattening the subquery and re-inlining
``COALESCE``. ``key_candidates`` is trusted SQL written by the caller.
"""

from __future__ import annotations

from backend.core.security.sql_safety import validate_identifier


def row_security_from(table: str, alias: str, key_candidates: str) -> str:
    """A ``FROM`` item: ``{table} {alias}`` at the first non-null key candidate.

    ``key_candidates`` is a comma-separated SQL expression list, as passed to
    ``COALESCE``. Use it after ``FROM`` in a correlated subquery, or through
    :func:`row_security_join` in a join chain.
    """

    validate_identifier(table, "table")
    key = validate_identifier(f"{alias}_join_key", "alias")
    return (
        f"(SELECT COALESCE({key_candidates}) AS id OFFSET 0) {key} "
        f"JOIN {table} {alias} ON {alias}.id = {key}.id"
    )


def row_security_join(table: str, alias: str, key_candidates: str) -> str:
    """``JOIN {table} {alias}`` on the first non-null of ``key_candidates``.

    Extra join conditions may follow as ``AND ...``.
    """

    return f"CROSS JOIN LATERAL {row_security_from(table, alias, key_candidates)}"
