from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast

from attrs import define as _attrs_define

from ..models.summary_transitions_order_by import SummaryTransitionsOrderBy
from ..models.summary_transitions_rows import SummaryTransitionsRows
from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.transition_count_by import TransitionCountBy
    from ..models.transition_sequence import TransitionSequence


T = TypeVar("T", bound="SummaryTransitions")


@_attrs_define
class SummaryTransitions:
    """Entities whose group along ``dimension`` changed between consecutive windows.

    Attributes:
        dimension (str):
        count_by (list[TransitionCountBy] | Unset):
        cursor (None | str | Unset):
        limit (int | Unset):  Default: 10000.
        order_by (SummaryTransitionsOrderBy | Unset):  Default: SummaryTransitionsOrderBy.START.
        rows (SummaryTransitionsRows | Unset):  Default: SummaryTransitionsRows.MOVES.
        sequence (None | TransitionSequence | Unset):
        values (list[str] | Unset):
    """

    dimension: str
    count_by: list[TransitionCountBy] | Unset = UNSET
    cursor: None | str | Unset = UNSET
    limit: int | Unset = 10000
    order_by: SummaryTransitionsOrderBy | Unset = SummaryTransitionsOrderBy.START
    rows: SummaryTransitionsRows | Unset = SummaryTransitionsRows.MOVES
    sequence: None | TransitionSequence | Unset = UNSET
    values: list[str] | Unset = UNSET

    def to_dict(self) -> dict[str, Any]:
        from ..models.transition_sequence import TransitionSequence  # noqa: PLC0415

        dimension = self.dimension

        count_by: list[dict[str, Any]] | Unset = UNSET
        if not isinstance(self.count_by, Unset):
            count_by = []
            for count_by_item_data in self.count_by:
                count_by_item = count_by_item_data.to_dict()
                count_by.append(count_by_item)

        cursor: None | str | Unset
        if isinstance(self.cursor, Unset):
            cursor = UNSET
        else:
            cursor = self.cursor

        limit = self.limit

        order_by: str | Unset = UNSET
        if not isinstance(self.order_by, Unset):
            order_by = self.order_by.value

        rows: str | Unset = UNSET
        if not isinstance(self.rows, Unset):
            rows = self.rows.value

        sequence: dict[str, Any] | None | Unset
        if isinstance(self.sequence, Unset):
            sequence = UNSET
        elif isinstance(self.sequence, TransitionSequence):
            sequence = self.sequence.to_dict()
        else:
            sequence = self.sequence

        values: list[str] | Unset = UNSET
        if not isinstance(self.values, Unset):
            values = self.values

        field_dict: dict[str, Any] = {}

        field_dict.update(
            {
                "dimension": dimension,
            }
        )
        if count_by is not UNSET:
            field_dict["count_by"] = count_by
        if cursor is not UNSET:
            field_dict["cursor"] = cursor
        if limit is not UNSET:
            field_dict["limit"] = limit
        if order_by is not UNSET:
            field_dict["order_by"] = order_by
        if rows is not UNSET:
            field_dict["rows"] = rows
        if sequence is not UNSET:
            field_dict["sequence"] = sequence
        if values is not UNSET:
            field_dict["values"] = values

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.transition_count_by import TransitionCountBy  # noqa: PLC0415
        from ..models.transition_sequence import TransitionSequence  # noqa: PLC0415

        d = dict(src_dict)
        dimension = d.pop("dimension")

        _count_by = d.pop("count_by", UNSET)
        count_by: list[TransitionCountBy] | Unset = UNSET
        if _count_by is not UNSET:
            count_by = []
            for count_by_item_data in _count_by:
                count_by_item = TransitionCountBy.from_dict(count_by_item_data)

                count_by.append(count_by_item)

        def _parse_cursor(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        cursor = _parse_cursor(d.pop("cursor", UNSET))

        limit = d.pop("limit", UNSET)

        _order_by = d.pop("order_by", UNSET)
        order_by: SummaryTransitionsOrderBy | Unset
        if isinstance(_order_by, Unset):
            order_by = UNSET
        else:
            order_by = SummaryTransitionsOrderBy(_order_by)

        _rows = d.pop("rows", UNSET)
        rows: SummaryTransitionsRows | Unset
        if isinstance(_rows, Unset):
            rows = UNSET
        else:
            rows = SummaryTransitionsRows(_rows)

        def _parse_sequence(data: object) -> None | TransitionSequence | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                if not isinstance(data, dict) or set(data) - {
                    "end",
                    "start",
                }:
                    raise TypeError("Unexpected fields in closed response")
                if "end" not in data:
                    raise TypeError("Missing required response field")
                if "end" in data:
                    field_value = data["end"]
                    if type(field_value) not in [str]:
                        raise TypeError("Invalid response field type")
                if "start" not in data:
                    raise TypeError("Missing required response field")
                if "start" in data:
                    field_value = data["start"]
                    if type(field_value) not in [str]:
                        raise TypeError("Invalid response field type")

                sequence_type_0 = TransitionSequence.from_dict(data)

                return sequence_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | TransitionSequence | Unset, data)

        sequence = _parse_sequence(d.pop("sequence", UNSET))

        values = cast(list[str], d.pop("values", UNSET))

        summary_transitions = cls(
            dimension=dimension,
            count_by=count_by,
            cursor=cursor,
            limit=limit,
            order_by=order_by,
            rows=rows,
            sequence=sequence,
            values=values,
        )

        return summary_transitions
