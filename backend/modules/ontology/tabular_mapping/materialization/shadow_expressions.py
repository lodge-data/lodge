"""Native scalar expressions matching time-series observation semantics."""

from backend.modules.ontology.tabular_mapping.materialization.native_store import quote


def present(expression: str, kind: str) -> str:
    if kind == "VARCHAR":
        return f"{expression} IS NOT NULL AND {expression} != ''"
    if kind in {"FLOAT", "DOUBLE"}:
        return f"{expression} IS NOT NULL AND isfinite({expression})"
    return f"{expression} IS NOT NULL"


def finite_number(expression: str, kind: str) -> str:
    if kind == "BOOLEAN":
        return "NULL::DOUBLE"
    cast = f"try_cast({expression} AS DOUBLE)"
    return f"CASE WHEN isfinite({cast}) THEN {cast} END"


def identity_group_json(expression: str, kind: str) -> str:
    # Python identity tuples consider -0.0 and +0.0 equal. Group them
    # before invoking row_key_for, which then sees the first observed sign.
    if kind in {"FLOAT", "DOUBLE"}:
        normalized = (
            f"CASE WHEN NOT isfinite({expression}) THEN NULL "
            f"WHEN {expression} = 0 THEN 0.0 ELSE {expression} END"
        )
        return safe_json(normalized, kind)
    return safe_json(expression, kind)


def timestamp_order(expression: str, kind: str, key_index: int | None) -> str:
    if key_index is not None:
        return (
            "struct_pack("
            f"rank := {quote(f'__lodge_stamp_rank_{key_index}')}, "
            f"num := {quote(f'__lodge_stamp_number_{key_index}')}, "
            f"text := {quote(f'__lodge_stamp_text_{key_index}')})"
        )
    if kind == "BOOLEAN":
        text = f"CASE WHEN {expression} THEN 'True' ELSE 'False' END"
        return f"struct_pack(rank := -1, num := 0.0, text := {text})"
    if kind in {
        "TINYINT",
        "SMALLINT",
        "INTEGER",
        "BIGINT",
        "HUGEINT",
        "FLOAT",
        "DOUBLE",
    } or kind.startswith("DECIMAL"):
        return f"struct_pack(rank := 0, num := cast({expression} AS DOUBLE), text := '')"
    if kind == "DATE" or kind.startswith("TIMESTAMP"):
        return f"struct_pack(rank := 1, num := epoch({expression}), text := '')"
    text = f"trim(cast({expression} AS VARCHAR))"
    if kind.startswith("TIME"):
        return f"struct_pack(rank := -1, num := 0.0, text := {text})"
    parsed = f"try_cast({text} AS TIMESTAMPTZ)"
    digits = f"regexp_full_match({text}, '[0-9]+')"
    return (
        "struct_pack("
        f"rank := CASE WHEN {parsed} IS NOT NULL THEN 1 WHEN {digits} THEN 0 ELSE -1 END, "
        f"num := CASE WHEN {parsed} IS NOT NULL THEN epoch({parsed}) "
        f"WHEN {digits} THEN cast({text} AS DOUBLE) ELSE 0.0 END, "
        f"text := CASE WHEN {parsed} IS NULL AND NOT {digits} THEN {text} ELSE '' END)"
    )


def safe_json(expression: str, kind: str) -> str:
    if kind.startswith("MAP("):
        return (
            "to_json(list_transform(map_entries("
            f"{expression}), entry -> struct_pack(key := entry.key, value := entry.value)))"
        )
    if kind.startswith("DECIMAL"):
        return f"to_json(cast({expression} AS VARCHAR))"
    if kind == "DATE":
        return f"to_json(strftime({expression}, '%Y-%m-%d'))"
    if kind.startswith("TIME") and not kind.startswith("TIMESTAMP"):
        return f"to_json(cast({expression} AS VARCHAR))"
    if kind == "TIMESTAMP WITH TIME ZONE":
        return (
            "to_json(replace(cast(timezone('UTC', "
            f"{expression}) AS VARCHAR), ' ', 'T') || '+00:00')"
        )
    if kind.startswith("TIMESTAMP"):
        return f"to_json(replace(cast({expression} AS VARCHAR), ' ', 'T'))"
    if kind == "BLOB":
        return f"to_json(cast({expression} AS VARCHAR))"
    if kind in {"FLOAT", "DOUBLE"}:
        return f"CASE WHEN isfinite({expression}) THEN to_json({expression}) ELSE 'null' END"
    return f"to_json({expression})"


SHADOW_FUNCTIONS = frozenset({"latest", "first", "count", "mean", "sum", "min", "max"})


def shadow_aggregate(
    function, *, value, value_kind, stamp, stamp_kind, ordinal, stamp_key_index=None
):
    """One native reduction contract for materialization and source verification."""
    if function not in SHADOW_FUNCTIONS:
        raise ValueError("Unsupported time-series shadow reduction")
    valid = f"({present(value, value_kind)}) AND ({present(stamp, stamp_kind)})"
    # NULL arguments avoid per-aggregate FILTER copies of a wide input chunk.
    if function in {"latest", "first"}:
        serialized = safe_json(value, value_kind)
        order = timestamp_order(stamp, stamp_kind, stamp_key_index)
        direction = "arg_max" if function == "latest" else "arg_min"
        return (
            f"{direction}(CASE WHEN {valid} THEN {serialized} END, "
            f"struct_pack(stamp := {order}, ordinal := {ordinal}))"
        )
    if function == "count":
        count = f"count(CASE WHEN {valid} THEN 1 END)"
        return f"CASE WHEN {count} > 0 THEN {count} END"
    number = finite_number(value, value_kind)
    return f"{function}(CASE WHEN {valid} THEN {number} END)"
