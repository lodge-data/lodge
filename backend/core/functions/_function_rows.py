"""A table's rows, read from disk as function code asks for them.

Copied beside ``_function_runner.py`` into the sandbox when an input table is
too large to hold in memory, so it imports only the standard library.

Function code is written against an ordinary list of dicts, and that contract
holds here: looping, ``len``, indexing, slicing, ``isinstance(rows, list)`` and
changing a row all give what a list would. Only rows the code keeps, and rows
it changes, stay in memory. Anything that rearranges the list reads it all.
"""

from __future__ import annotations

import json
from array import array
from collections.abc import Iterator
from typing import Any, NoReturn, SupportsIndex
from weakref import WeakValueDictionary


class _Unread:
    """Fills the underlying list, so code that bypasses this class fails loudly."""

    def __repr__(self) -> str:
        return "<row not read yet>"


_UNREAD = _Unread()


def _refuse_nested_change(self: object, *_args: object, **_kwargs: object) -> NoReturn:
    raise TypeError(
        "this table is read from disk one row at a time, so a change inside a nested "
        "value would be lost. Copy the value, change the copy, and assign it to the row."
    )


class _NestedList(list):
    append = extend = insert = remove = pop = clear = sort = reverse = _refuse_nested_change
    __setitem__ = __delitem__ = __iadd__ = __imul__ = _refuse_nested_change

    def __reduce_ex__(self, _protocol: SupportsIndex) -> tuple[Any, ...]:
        return (list, (list(self),))


class _NestedDict(dict):
    update = setdefault = pop = popitem = clear = _refuse_nested_change
    __setitem__ = __delitem__ = __ior__ = _refuse_nested_change

    def __reduce_ex__(self, _protocol: SupportsIndex) -> tuple[Any, ...]:
        return (dict, (dict(self),))


def _nested(value: Any) -> Any:
    if isinstance(value, dict):
        return _NestedDict((key, _nested(item)) for key, item in value.items())
    if isinstance(value, list):
        return _NestedList(_nested(item) for item in value)
    return value


class _Row(dict):
    """One row. Changing it keeps it in memory, so the change is still there later."""

    def __init__(self, values: dict[str, Any], index: int, changed: dict[int, _Row]) -> None:
        super().__init__((key, _nested(value)) for key, value in values.items())
        self._index = index
        self._changed = changed

    def _keep(self) -> None:
        self._changed[self._index] = self

    def __setitem__(self, key: Any, value: Any) -> None:
        self._keep()
        super().__setitem__(key, value)

    def __delitem__(self, key: Any) -> None:
        self._keep()
        super().__delitem__(key)

    def __ior__(self, other: Any) -> _Row:  # type: ignore[override,misc]
        self._keep()
        super().update(other)
        return self

    def update(self, *args: Any, **kwargs: Any) -> None:
        self._keep()
        super().update(*args, **kwargs)

    def setdefault(self, key: Any, default: Any = None) -> Any:
        self._keep()
        return super().setdefault(key, default)

    def pop(self, *args: Any) -> Any:
        self._keep()
        return super().pop(*args)

    def popitem(self) -> tuple[Any, Any]:
        self._keep()
        return super().popitem()

    def clear(self) -> None:
        self._keep()
        super().clear()

    def __copy__(self) -> dict[str, Any]:
        return dict(self)

    def __reduce_ex__(self, _protocol: SupportsIndex) -> tuple[Any, ...]:
        return (dict, (dict(self),))


class StagedRows(list):
    """The rows of one staged table: a list that reads each row when it is used."""

    def __init__(self, rows_path: str, offsets_path: str) -> None:
        offsets = array("Q")
        with open(offsets_path, "rb") as handle:  # noqa: PTH123 - runtime-provided path
            offsets.frombytes(handle.read())
        super().__init__([_UNREAD] * len(offsets))
        self._offsets = offsets
        self._file: Any = open(rows_path, "rb")  # noqa: PTH123, SIM115 - open for the run
        # Two references to one row must be the same object, as in a list.
        self._live: WeakValueDictionary[int, _Row] = WeakValueDictionary()
        self._changed: dict[int, _Row] = {}

    def _read(self, index: int) -> Any:
        row = self._live.get(index)
        if row is None:
            self._file.seek(self._offsets[index])
            row = _Row(json.loads(self._file.readline()), index, self._changed)
            self._live[index] = row
        return row

    def _load(self) -> None:
        """Read every row, after which this is an ordinary list."""
        if self._file is None:
            return
        rows = [self._read(index) for index in range(len(self))]
        super().__setitem__(slice(None), rows)
        self._file.close()
        self._file = None

    def __getitem__(self, key: Any) -> Any:
        if self._file is None:
            return super().__getitem__(key)
        if isinstance(key, slice):
            return [self._read(index) for index in range(*key.indices(len(self)))]
        return self._read(range(len(self))[key])

    def __iter__(self) -> Iterator[Any]:
        index = 0
        while index < len(self):
            yield self[index]
            index += 1

    def __reversed__(self) -> Iterator[Any]:
        for index in range(len(self) - 1, -1, -1):
            yield self[index]

    def __contains__(self, value: object) -> bool:
        return any(row is value or row == value for row in self)

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, list):
            return NotImplemented
        return len(self) == len(other) and all(
            mine == theirs for mine, theirs in zip(self, other, strict=True)
        )

    def __ne__(self, other: object) -> bool:
        result = self.__eq__(other)
        return result if result is NotImplemented else not result

    __hash__ = None  # type: ignore[assignment]

    def __repr__(self) -> str:
        return repr(list(self))

    def __add__(self, other: Any) -> Any:
        return list(self) + other

    def __radd__(self, other: Any) -> Any:
        return other + list(self)

    def __mul__(self, count: Any) -> Any:
        return list(self) * count

    __rmul__ = __mul__

    def copy(self) -> list[Any]:
        return list(self)

    __copy__ = copy

    def __reduce_ex__(self, _protocol: SupportsIndex) -> tuple[Any, ...]:
        return (list, (list(self),))

    def count(self, value: Any) -> int:
        return sum(1 for row in self if row is value or row == value)

    def index(self, value: Any, start: Any = 0, stop: Any = None) -> int:
        for position in range(*slice(start, stop).indices(len(self))):
            row = self[position]
            if row is value or row == value:
                return position
        raise ValueError(f"{value!r} is not in list")


def _after_loading(name: str) -> Any:
    change = getattr(list, name)

    def method(self: StagedRows, *args: Any, **kwargs: Any) -> Any:
        self._load()
        return change(self, *args, **kwargs)

    method.__name__ = name
    return method


for _name in (
    "append",
    "clear",
    "extend",
    "insert",
    "pop",
    "remove",
    "reverse",
    "sort",
    "__delitem__",
    "__iadd__",
    "__imul__",
    "__setitem__",
):
    setattr(StagedRows, _name, _after_loading(_name))
