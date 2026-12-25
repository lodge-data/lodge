"""Per-batch memoized builders for recovery source observations."""

from operator import itemgetter

import pyarrow.types as arrow_types


def _batch_lookup(batch, columns, build):
    # Arrow fixes each column's Python representation for the whole batch. Only
    # cache types whose equality preserves the canonical identity representation;
    # floats and decimals, including signed zero, always use the normal builder.
    if not columns:
        # Nothing in the row feeds the value (an interval of fixed mapping
        # dates): build it on first use and share it for the whole batch.
        built = []

        def constant(row):
            if not built:
                built.append(build(row))
            return built[0]

        return constant
    for column in columns:
        kind = batch.schema.field(column).type
        if not any(
            check(kind)
            for check in (
                arrow_types.is_string,
                arrow_types.is_large_string,
                arrow_types.is_integer,
                arrow_types.is_boolean,
                arrow_types.is_null,
            )
        ):
            return build
    key_for = itemgetter(*columns)
    cache = {}

    def lookup(row):
        key = key_for(row)
        if key not in cache:
            cache[key] = build(row)
        return cache[key]

    return lookup
