from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.timeseries_transition_pair import TimeseriesTransitionPair
    from ..models.timeseries_transition_within import TimeseriesTransitionWithin


T = TypeVar("T", bound="TimeseriesSummaryTransitions")


@_attrs_define
class TimeseriesSummaryTransitions:
    """Transitions along one group-by dimension between consecutive requested windows.

    ``counts`` rows are ``[pair_index, keys, present, moved, stayed, departed,
    unsequenced]`` with ``keys`` aligned to ``count_by`` and evaluated on each
    entity's membership in the pair's earlier window. ``membership_counts`` rows
    are ``[window_index, keys, memberships, entities]`` over every membership in
    the window. ``rows`` follow ``row_columns``: window positions index
    ``windows``, value lists align with ``values``, and ``prior_values`` is the
    entity's last membership in the window before ``from_window`` (null when
    that window was not requested or held no membership).

        Attributes:
            count_by (list[str]):
            count_columns (list[str]):
            counts (list[list[Any]]):
            dimension (str):
            has_more (bool):
            membership_counts (list[list[Any]]):
            pairs (list[TimeseriesTransitionPair]):
            row_columns (list[str]):
            row_count (int): Rows across every page of this read.
            rows (list[list[Any]]):
            values (list[str]):
            windows (list[str]):
            within (list[TimeseriesTransitionWithin]):
            next_cursor (None | str | Unset): Pass as projection.transitions.cursor for the next page.
    """

    count_by: list[str]
    count_columns: list[str]
    counts: list[list[Any]]
    dimension: str
    has_more: bool
    membership_counts: list[list[Any]]
    pairs: list[TimeseriesTransitionPair]
    row_columns: list[str]
    row_count: int
    rows: list[list[Any]]
    values: list[str]
    windows: list[str]
    within: list[TimeseriesTransitionWithin]
    next_cursor: None | str | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        count_by = self.count_by

        count_columns = self.count_columns

        counts = []
        for counts_item_data in self.counts:
            counts_item = counts_item_data

            counts.append(counts_item)

        dimension = self.dimension

        has_more = self.has_more

        membership_counts = []
        for membership_counts_item_data in self.membership_counts:
            membership_counts_item = membership_counts_item_data

            membership_counts.append(membership_counts_item)

        pairs = []
        for pairs_item_data in self.pairs:
            pairs_item = pairs_item_data.to_dict()
            pairs.append(pairs_item)

        row_columns = self.row_columns

        row_count = self.row_count

        rows = []
        for rows_item_data in self.rows:
            rows_item = rows_item_data

            rows.append(rows_item)

        values = self.values

        windows = self.windows

        within = []
        for within_item_data in self.within:
            within_item = within_item_data.to_dict()
            within.append(within_item)

        next_cursor: None | str | Unset
        if isinstance(self.next_cursor, Unset):
            next_cursor = UNSET
        else:
            next_cursor = self.next_cursor

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "count_by": count_by,
                "count_columns": count_columns,
                "counts": counts,
                "dimension": dimension,
                "has_more": has_more,
                "membership_counts": membership_counts,
                "pairs": pairs,
                "row_columns": row_columns,
                "row_count": row_count,
                "rows": rows,
                "values": values,
                "windows": windows,
                "within": within,
            }
        )
        if next_cursor is not UNSET:
            field_dict["next_cursor"] = next_cursor

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.timeseries_transition_pair import TimeseriesTransitionPair  # noqa: PLC0415
        from ..models.timeseries_transition_within import TimeseriesTransitionWithin  # noqa: PLC0415

        d = dict(src_dict)
        count_by = cast(list[str], d.pop("count_by"))

        count_columns = cast(list[str], d.pop("count_columns"))

        counts = []
        _counts = d.pop("counts")
        for counts_item_data in _counts:
            counts_item = cast(list[Any], counts_item_data)

            counts.append(counts_item)

        dimension = d.pop("dimension")

        has_more = d.pop("has_more")

        membership_counts = []
        _membership_counts = d.pop("membership_counts")
        for membership_counts_item_data in _membership_counts:
            membership_counts_item = cast(list[Any], membership_counts_item_data)

            membership_counts.append(membership_counts_item)

        pairs = []
        _pairs = d.pop("pairs")
        for pairs_item_data in _pairs:
            pairs_item = TimeseriesTransitionPair.from_dict(pairs_item_data)

            pairs.append(pairs_item)

        row_columns = cast(list[str], d.pop("row_columns"))

        row_count = d.pop("row_count")

        rows = []
        _rows = d.pop("rows")
        for rows_item_data in _rows:
            rows_item = cast(list[Any], rows_item_data)

            rows.append(rows_item)

        values = cast(list[str], d.pop("values"))

        windows = cast(list[str], d.pop("windows"))

        within = []
        _within = d.pop("within")
        for within_item_data in _within:
            within_item = TimeseriesTransitionWithin.from_dict(within_item_data)

            within.append(within_item)

        def _parse_next_cursor(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        next_cursor = _parse_next_cursor(d.pop("next_cursor", UNSET))

        timeseries_summary_transitions = cls(
            count_by=count_by,
            count_columns=count_columns,
            counts=counts,
            dimension=dimension,
            has_more=has_more,
            membership_counts=membership_counts,
            pairs=pairs,
            row_columns=row_columns,
            row_count=row_count,
            rows=rows,
            values=values,
            windows=windows,
            within=within,
            next_cursor=next_cursor,
        )

        timeseries_summary_transitions.additional_properties = d
        return timeseries_summary_transitions

    @property
    def additional_keys(self) -> list[str]:
        return list(self.additional_properties.keys())

    def __getitem__(self, key: str) -> Any:
        return self.additional_properties[key]

    def __setitem__(self, key: str, value: Any) -> None:
        self.additional_properties[key] = value

    def __delitem__(self, key: str) -> None:
        del self.additional_properties[key]

    def __contains__(self, key: str) -> bool:
        return key in self.additional_properties
