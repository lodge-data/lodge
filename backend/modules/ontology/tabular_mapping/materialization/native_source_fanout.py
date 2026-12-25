"""SQL for reading a ``json_array`` relationship source column natively.

The native engine compiles relationship resolution into DuckDB rather than
walking rows, so a fanned mapping needs the fan expressed as SQL. The rules
here are the SQL half of ``source_value_format``; the Python half lives in
``tabular_mapping.source_value_format`` and the two must agree exactly,
because the same mapping can be materialized by either engine and an edge
that exists under one and not the other is worse than no fan-out at all.

The element representation is the key to that agreement. ``json_extract``
yields each element as its own JSON text -- a string element comes back
quoted, a number bare -- so ``json.loads`` on that text reproduces exactly
what the Python engine's ``json.loads`` of the whole array produced. Reading
elements as VARCHAR instead would erase the difference between ``["5"]`` and
``[5]``, and the target identity coercion treats those as different keys on
purpose.
"""

from __future__ import annotations

from backend.modules.ontology.tabular_mapping.materialization.native_store import quote

# The column a fanned source relation exposes in place of the array column.
# The double underscore prefix matches the engine's other internal columns and
# keeps it out of any namespace a source table could occupy.
FAN_COLUMN = "__lodge_fanned_source_value"

# The engine's own per-row identity on the prepared source. Exported so the
# modules that report on fanned rows name the column once.
ROW_ORDINAL = "__lodge_prepare_ordinal"

# JSON text for the two element values that mean "no key here". Python drops
# ``None`` and ``""`` from an array; these are their JSON spellings. A string
# element whose *content* is "null" serialises as '"null"' and is kept, in
# both engines.
_BLANK_ELEMENTS = ("'null'", "'\"\"'")


def _populated(column: str) -> str:
    """Whether the cell says anything at all.

    NULL and whitespace both mean the source did not populate the column,
    which is not an error and names no target.
    """

    col = quote(column)
    return f"{col} IS NOT NULL AND trim(CAST({col} AS VARCHAR)) <> ''"


def _fanned_array_predicate(column: str) -> str:
    """Rows whose cell is a usable JSON array.

    ``json_type`` of a JSON ``null`` literal is ``'NULL'``, which is a
    populated cell that still names nothing; it is excluded from the fan here
    and, deliberately, from ``invalid_array_predicate`` too.
    """

    col = quote(column)
    return (
        f"{_populated(column)} AND json_valid({col}) AND json_type({col}) = 'ARRAY'"
    )


def invalid_array_predicate(column: str) -> str:
    """Rows a json_array mapping cannot read.

    A populated cell that is not JSON, or is JSON but not an array: an object,
    or a bare scalar such as ``"WYZ110"`` without its brackets. Those are
    counted as failed rows and reported by index rather than skipped, because
    every one of them means the mapping is pointed at the wrong column and
    silence there produces an empty graph with nothing to explain it.

    ``json_valid`` returns NULL rather than false for a NULL input, so the
    comparison is ``IS NOT TRUE`` and not ``NOT``.
    """

    col = quote(column)
    return (
        f"{_populated(column)} AND (json_valid({col}) IS NOT TRUE "
        f"OR json_type({col}) NOT IN ('ARRAY', 'NULL'))"
    )


def fanned_source_relation(column: str) -> str:
    """A subquery standing in for the source, one row per array element.

    Every other column survives, because the entity identity join runs against
    this same relation and dropping one would detach each fanned edge from the
    row that produced it.

    The dedup and the blank filter both run on the list, before ``unnest``
    widens the relation, so the rows the engine carries are already the rows it
    will use. Doing it afterwards would mean a window function partitioned by
    an almost-unique key, which is a pipeline breaker: DuckDB would buffer and
    sort every element of every row, each still carrying the full source
    payload, before emitting anything.

    ``list_distinct`` is enough because the elements being compared are the
    identical JSON texts ``json_extract`` produced, so which duplicate survives
    is unobservable. The ``VARCHAR[]`` cast is what makes that comparison
    textual, and it is also what preserves the distinction between ``["5"]``
    and ``[5]`` that the target identity coercion depends on.

    Rows whose cell is empty, NULL or an empty array contribute nothing, and
    rows whose cell is unreadable are excluded here and reported separately by
    ``invalid_array_predicate``.
    """

    col = quote(column)
    return f"""(
        SELECT * EXCLUDE ({col}), unnest(
            list_distinct(
                list_filter(
                    json_extract({col}, '$[*]')::VARCHAR[],
                    element -> element IS NOT NULL
                        AND element NOT IN ({", ".join(_BLANK_ELEMENTS)})
                )
            )
        ) AS {quote(FAN_COLUMN)}
        FROM {{relation}}
        WHERE {_fanned_array_predicate(column)}
    )""".replace("{relation}", "lodge_source")


__all__ = [
    "FAN_COLUMN",
    "ROW_ORDINAL",
    "fanned_source_relation",
    "invalid_array_predicate",
]
