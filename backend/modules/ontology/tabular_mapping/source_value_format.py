"""How a relationship mapping reads its source column: one key, or a list of them.

A feed that names several targets from one row usually does it in one column.
NOAA alerts carry ``affectedZones`` as a JSON array of zone URLs and most of
them have no geometry at all, so that array is the only place the alert says
where it applies; GDACS carries ``affectedcountries`` the same way. The
http_dataset connector deliberately leaves lists alone -- flattening expands
nested objects into columns and serialises anything still nested as compact
JSON text -- so the array arrives intact, as text, and a scalar mapping
matches it against nothing.

``source_value_format`` says which of those two shapes the column holds:

``scalar``
    The column is one key. This is the default and the historical behaviour.

``json_array``
    The column is a JSON array of keys, and the row contributes one edge per
    element.

The rules below are shared by both materialization engines. They have to be:
the native engine compiles the fan-out into SQL and the Python engine walks
rows, and a row that fails in one must fail in the other, or the same mapping
would produce different graphs depending on which engine ran it.
"""

from __future__ import annotations

import json
from typing import Any

from backend.modules.ontology.tabular_mapping.common import MappingValidationError
from backend.modules.ontology.tabular_mapping.materialization.row_errors import RowDataError

SCALAR_FORMAT = "scalar"
JSON_ARRAY_FORMAT = "json_array"
SOURCE_VALUE_FORMATS = (SCALAR_FORMAT, JSON_ARRAY_FORMAT)

# What a bad cell is described BY. The row failures these messages land in
# persist on the run and are readable by anyone who can see the run, so they
# describe the value's shape rather than quoting it: the failure that produces
# them is a mapping pointed at the wrong column, and the wrong column is as
# likely as not to hold something personal. The shape is what diagnoses the
# mistake anyway -- "this is an object, not an array" -- and an operator who
# needs the value can read the row.


def normalize_source_value_format(value: Any, *, label: str) -> str:
    """Return the configured format, rejecting anything outside the vocabulary.

    Absent means ``scalar``. A typo must not silently mean ``scalar`` either,
    which is why an unknown string raises rather than falling back: a mapping
    that meant to fan out and quietly did not would look like a source with no
    matching targets, and that is the hardest kind of bug to see.
    """

    if value is None:
        return SCALAR_FORMAT
    if not isinstance(value, str) or value not in SOURCE_VALUE_FORMATS:
        raise MappingValidationError(
            f"{label} must be one of {list(SOURCE_VALUE_FORMATS)}; got {value!r}."
        )
    return value


def is_fanned(rel: dict[str, Any]) -> bool:
    """Whether this relationship entry fans one row into many edges."""

    return rel.get("source_value_format") == JSON_ARRAY_FORMAT


def fanned_source_values(value: Any, *, column: str, row_index: int) -> list[Any]:
    """The keys one ``json_array`` cell contributes, in source order.

    Empty result cases, all of which mean "this row names no target" and are
    indistinguishable from today's NULL scalar:

    - ``None`` or an empty/blank string: the column was not populated.
    - ``[]``: the source said explicitly that nothing is named.
    - JSON ``null``.
    - Elements that are themselves null or empty, which are dropped
      individually; a two-element array with one blank yields one key, the
      same rule a scalar column already applies to its single value.

    Repeats collapse to their first occurrence. An array naming the same zone
    twice describes one edge, and emitting it twice would make the bundle
    observe an edge whose multiplicity means nothing.

    The keys come back in source order here, but that is a convenience of this
    implementation and not part of the contract: the native engine's fan emits
    its elements in an order the surrounding joins are free to change, so only
    the SET of keys is guaranteed to match between the two.

    Anything else is a ``RowDataError``: valid JSON that is not an array (an
    object, a bare number) or text that is not JSON at all. Those are counted
    as failed rows and reported with their row index, rather than skipped --
    a column configured as an array but holding something else is a mapping
    pointed at the wrong column, and silence there produces an empty graph
    with no explanation.
    """

    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        # Some sources arrive already decoded, for example a JSON connector
        # that kept the list rather than a driver handing back text.
        return _distinct_keys(value)
    if not isinstance(value, str):
        raise RowDataError(_not_an_array(value, column=column, row_index=row_index))
    text = value.strip()
    if not text:
        return []
    try:
        decoded = json.loads(text)
    except ValueError as exc:
        raise RowDataError(
            f"row {row_index}: column {column!r} is mapped as json_array but does "
            f"not hold JSON ({exc}); the cell is {_describe(text)}"
        ) from exc
    if decoded is None:
        return []
    if not isinstance(decoded, list):
        raise RowDataError(_not_an_array(decoded, column=column, row_index=row_index))
    return _distinct_keys(decoded)


def decode_fanned_element(text: Any) -> Any:
    """The Python value behind one element of a natively fanned array.

    The native engine unnests with ``json_extract``, which yields each element
    as its own JSON text, precisely so this decode reproduces what the Python
    engine's ``json.loads`` of the whole array produced. Reading elements as
    plain text instead would make ``["5"]`` and ``[5]`` the same key, and the
    target identity coercion treats those as different on purpose.

    Returns ``None`` for anything unreadable. The SQL fan already excluded the
    cells that cannot decode, so an undecodable element here means the SQL and
    Python guards have drifted apart; the caller drops that identity and
    records it rather than failing a whole run on one row.
    """

    if not isinstance(text, str):
        return None
    try:
        value = json.loads(text)
    except ValueError:
        return None
    if value is None or value == "":
        return None
    return value


def _distinct_keys(values: Any) -> list[Any]:
    keys: list[Any] = []
    seen: set[Any] = set()
    for item in values:
        if item is None or item == "":
            continue
        try:
            if item in seen:
                continue
            seen.add(item)
        except TypeError:
            # An unhashable element cannot be a target identity anyway; let it
            # through so the identity coercion downstream rejects it by name
            # rather than failing here on a detail of the dedup.
            pass
        keys.append(item)
    return keys


def _not_an_array(value: Any, *, column: str, row_index: int) -> str:
    return (
        f"row {row_index}: column {column!r} is mapped as json_array but holds "
        f"{_json_shape(value)}, not an array"
    )


def _json_shape(value: Any) -> str:
    """What a decoded value is, in the vocabulary of the format it failed."""

    if isinstance(value, dict):
        return f"a JSON object with {len(value)} key(s)"
    if isinstance(value, bool):
        return "a JSON boolean"
    if isinstance(value, (int, float)):
        return "a JSON number"
    if isinstance(value, str):
        return f"a JSON string of {len(value)} character(s)"
    return f"a {type(value).__name__}"


def _describe(text: str) -> str:
    """A cell's size and opening character, with none of its content."""

    opening = text.lstrip()[:1]
    if not opening:
        return "blank"
    return f"{len(text)} character(s) starting with {opening!r}"


__all__ = [
    "JSON_ARRAY_FORMAT",
    "SCALAR_FORMAT",
    "SOURCE_VALUE_FORMATS",
    "decode_fanned_element",
    "fanned_source_values",
    "is_fanned",
    "normalize_source_value_format",
]
