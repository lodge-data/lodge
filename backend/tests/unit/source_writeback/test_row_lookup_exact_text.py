"""Write-back finds a stored row by the identity exactly as the source spells it."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import pyarrow as pa
import pytest

from backend.core.tables.storage.row_scan import RowPredicates, filter_arrow_table
from backend.modules.ontology.source_writeback.row_lineage import _rows_where
from backend.tests.support.row_stream_helpers import fake_row_stream

SNAPSHOT = pa.table(
    {
        "key": pa.array(["INV-1044", "inv-1044", " INV-1044", "0042", "42", None]),
        "number": pa.array([1, 2, 3, 4, 5, 6]),
    }
)


def _lookup(equals: dict[str, Any], snapshot: Any = SNAPSHOT) -> list[int]:
    """Rows found through the same Arrow filter a stored snapshot is read with."""

    @contextmanager
    def arrow_stream(*_args: Any, row_filter: RowPredicates, **_kwargs: Any) -> Iterator[Any]:
        rows = filter_arrow_table(snapshot, row_filter).to_pylist()
        yield fake_row_stream(rows)

    found = _rows_where(
        None,  # type: ignore[arg-type]
        None,  # type: ignore[arg-type]
        None,
        equals,
        limit=10,
        open_stream=arrow_stream,
    )
    return [row["number"] for row in found]


@pytest.mark.parametrize(
    ("equals", "numbers"),
    [
        ({"key": "INV-1044"}, [1]),
        ({"key": "inv-1044"}, [2]),
        ({"key": "42"}, [5]),
        ({"key": "0042"}, [4]),
        ({"key": None}, [6]),
        ({"key": "INV-1044", "number": 1}, [1]),
        ({"key": "INV-1044", "number": 2}, []),
        ({"number": 3}, [3]),
        ({"number": 2**80}, []),
        ({"number": "3"}, []),
        ({"missing": "INV-1044"}, []),
    ],
)
def test_identity_lookup_matches_the_stored_text(
    equals: dict[str, Any], numbers: list[int]
) -> None:
    assert _lookup(equals) == numbers


def test_dictionary_encoded_text_is_matched_exactly_too() -> None:
    encoded = pa.table(
        {"key": SNAPSHOT.column("key").dictionary_encode(), "number": SNAPSHOT.column("number")}
    )
    assert _lookup({"key": "INV-1044"}, encoded) == [1]
