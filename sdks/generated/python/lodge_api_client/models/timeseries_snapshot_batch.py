from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.entity_batch_ref import EntityBatchRef
    from ..models.timeseries_snapshot_batch_summary_index_type_0 import TimeseriesSnapshotBatchSummaryIndexType0
    from ..models.timeseries_snapshot_item import TimeseriesSnapshotItem
    from ..models.timeseries_summary_format import TimeseriesSummaryFormat
    from ..models.timeseries_summary_projection import TimeseriesSummaryProjection
    from ..models.timeseries_summary_transitions import TimeseriesSummaryTransitions
    from ..models.timeseries_summary_window import TimeseriesSummaryWindow


T = TypeVar("T", bound="TimeseriesSnapshotBatch")


@_attrs_define
class TimeseriesSnapshotBatch:
    """
    Attributes:
        items (list[TimeseriesSnapshotItem]):
        as_of (datetime.datetime | None | Unset):
        effective_limit (int | None | Unset):
        has_more (bool | None | Unset):
        histories_complete (bool | None | Unset):
        next_cursor (None | str | Unset):
        refs (list[EntityBatchRef] | None | Unset): One entry per requested id, in request order, when the request
            listed `entity_ids`: merged ids redirect to their survivor, deleted ids carry their tombstone and unreadable ids
            are `not_found`.
        requested_limit (int | None | Unset):
        summaries_complete (bool | None | Unset):
        summary_format (None | TimeseriesSummaryFormat | Unset):
        summary_index (None | TimeseriesSnapshotBatchSummaryIndexType0 | Unset): Cohort projection requests only.
        summary_projection (None | TimeseriesSummaryProjection | Unset): Cohort requests only.
        summary_transitions (None | TimeseriesSummaryTransitions | Unset): Cohort projection requests with transitions
            only.
        summary_window (None | TimeseriesSummaryWindow | Unset):
    """

    items: list[TimeseriesSnapshotItem]
    as_of: datetime.datetime | None | Unset = UNSET
    effective_limit: int | None | Unset = UNSET
    has_more: bool | None | Unset = UNSET
    histories_complete: bool | None | Unset = UNSET
    next_cursor: None | str | Unset = UNSET
    refs: list[EntityBatchRef] | None | Unset = UNSET
    requested_limit: int | None | Unset = UNSET
    summaries_complete: bool | None | Unset = UNSET
    summary_format: None | TimeseriesSummaryFormat | Unset = UNSET
    summary_index: None | TimeseriesSnapshotBatchSummaryIndexType0 | Unset = UNSET
    summary_projection: None | TimeseriesSummaryProjection | Unset = UNSET
    summary_transitions: None | TimeseriesSummaryTransitions | Unset = UNSET
    summary_window: None | TimeseriesSummaryWindow | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        from ..models.timeseries_snapshot_batch_summary_index_type_0 import TimeseriesSnapshotBatchSummaryIndexType0  # noqa: PLC0415
        from ..models.timeseries_summary_format import TimeseriesSummaryFormat  # noqa: PLC0415
        from ..models.timeseries_summary_projection import TimeseriesSummaryProjection  # noqa: PLC0415
        from ..models.timeseries_summary_transitions import TimeseriesSummaryTransitions  # noqa: PLC0415
        from ..models.timeseries_summary_window import TimeseriesSummaryWindow  # noqa: PLC0415

        items = []
        for items_item_data in self.items:
            items_item = items_item_data.to_dict()
            items.append(items_item)

        as_of: None | str | Unset
        if isinstance(self.as_of, Unset):
            as_of = UNSET
        elif isinstance(self.as_of, datetime.datetime):
            as_of = self.as_of.isoformat()
        else:
            as_of = self.as_of

        effective_limit: int | None | Unset
        if isinstance(self.effective_limit, Unset):
            effective_limit = UNSET
        else:
            effective_limit = self.effective_limit

        has_more: bool | None | Unset
        if isinstance(self.has_more, Unset):
            has_more = UNSET
        else:
            has_more = self.has_more

        histories_complete: bool | None | Unset
        if isinstance(self.histories_complete, Unset):
            histories_complete = UNSET
        else:
            histories_complete = self.histories_complete

        next_cursor: None | str | Unset
        if isinstance(self.next_cursor, Unset):
            next_cursor = UNSET
        else:
            next_cursor = self.next_cursor

        refs: list[dict[str, Any]] | None | Unset
        if isinstance(self.refs, Unset):
            refs = UNSET
        elif isinstance(self.refs, list):
            refs = []
            for refs_type_0_item_data in self.refs:
                refs_type_0_item = refs_type_0_item_data.to_dict()
                refs.append(refs_type_0_item)

        else:
            refs = self.refs

        requested_limit: int | None | Unset
        if isinstance(self.requested_limit, Unset):
            requested_limit = UNSET
        else:
            requested_limit = self.requested_limit

        summaries_complete: bool | None | Unset
        if isinstance(self.summaries_complete, Unset):
            summaries_complete = UNSET
        else:
            summaries_complete = self.summaries_complete

        summary_format: dict[str, Any] | None | Unset
        if isinstance(self.summary_format, Unset):
            summary_format = UNSET
        elif isinstance(self.summary_format, TimeseriesSummaryFormat):
            summary_format = self.summary_format.to_dict()
        else:
            summary_format = self.summary_format

        summary_index: dict[str, Any] | None | Unset
        if isinstance(self.summary_index, Unset):
            summary_index = UNSET
        elif isinstance(self.summary_index, TimeseriesSnapshotBatchSummaryIndexType0):
            summary_index = self.summary_index.to_dict()
        else:
            summary_index = self.summary_index

        summary_projection: dict[str, Any] | None | Unset
        if isinstance(self.summary_projection, Unset):
            summary_projection = UNSET
        elif isinstance(self.summary_projection, TimeseriesSummaryProjection):
            summary_projection = self.summary_projection.to_dict()
        else:
            summary_projection = self.summary_projection

        summary_transitions: dict[str, Any] | None | Unset
        if isinstance(self.summary_transitions, Unset):
            summary_transitions = UNSET
        elif isinstance(self.summary_transitions, TimeseriesSummaryTransitions):
            summary_transitions = self.summary_transitions.to_dict()
        else:
            summary_transitions = self.summary_transitions

        summary_window: dict[str, Any] | None | Unset
        if isinstance(self.summary_window, Unset):
            summary_window = UNSET
        elif isinstance(self.summary_window, TimeseriesSummaryWindow):
            summary_window = self.summary_window.to_dict()
        else:
            summary_window = self.summary_window

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "items": items,
            }
        )
        if as_of is not UNSET:
            field_dict["as_of"] = as_of
        if effective_limit is not UNSET:
            field_dict["effective_limit"] = effective_limit
        if has_more is not UNSET:
            field_dict["has_more"] = has_more
        if histories_complete is not UNSET:
            field_dict["histories_complete"] = histories_complete
        if next_cursor is not UNSET:
            field_dict["next_cursor"] = next_cursor
        if refs is not UNSET:
            field_dict["refs"] = refs
        if requested_limit is not UNSET:
            field_dict["requested_limit"] = requested_limit
        if summaries_complete is not UNSET:
            field_dict["summaries_complete"] = summaries_complete
        if summary_format is not UNSET:
            field_dict["summary_format"] = summary_format
        if summary_index is not UNSET:
            field_dict["summary_index"] = summary_index
        if summary_projection is not UNSET:
            field_dict["summary_projection"] = summary_projection
        if summary_transitions is not UNSET:
            field_dict["summary_transitions"] = summary_transitions
        if summary_window is not UNSET:
            field_dict["summary_window"] = summary_window

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.entity_batch_ref import EntityBatchRef  # noqa: PLC0415
        from ..models.timeseries_snapshot_batch_summary_index_type_0 import TimeseriesSnapshotBatchSummaryIndexType0  # noqa: PLC0415
        from ..models.timeseries_snapshot_item import TimeseriesSnapshotItem  # noqa: PLC0415
        from ..models.timeseries_summary_format import TimeseriesSummaryFormat  # noqa: PLC0415
        from ..models.timeseries_summary_projection import TimeseriesSummaryProjection  # noqa: PLC0415
        from ..models.timeseries_summary_transitions import TimeseriesSummaryTransitions  # noqa: PLC0415
        from ..models.timeseries_summary_window import TimeseriesSummaryWindow  # noqa: PLC0415

        d = dict(src_dict)
        items = []
        _items = d.pop("items")
        for items_item_data in _items:
            items_item = TimeseriesSnapshotItem.from_dict(items_item_data)

            items.append(items_item)

        def _parse_as_of(data: object) -> datetime.datetime | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                as_of_type_0 = datetime.datetime.fromisoformat(data)

                return as_of_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None | Unset, data)

        as_of = _parse_as_of(d.pop("as_of", UNSET))

        def _parse_effective_limit(data: object) -> int | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(int | None | Unset, data)

        effective_limit = _parse_effective_limit(d.pop("effective_limit", UNSET))

        def _parse_has_more(data: object) -> bool | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(bool | None | Unset, data)

        has_more = _parse_has_more(d.pop("has_more", UNSET))

        def _parse_histories_complete(data: object) -> bool | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(bool | None | Unset, data)

        histories_complete = _parse_histories_complete(d.pop("histories_complete", UNSET))

        def _parse_next_cursor(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        next_cursor = _parse_next_cursor(d.pop("next_cursor", UNSET))

        def _parse_refs(data: object) -> list[EntityBatchRef] | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, list):
                    raise TypeError()
                refs_type_0 = []
                _refs_type_0 = data
                for refs_type_0_item_data in _refs_type_0:
                    refs_type_0_item = EntityBatchRef.from_dict(refs_type_0_item_data)

                    refs_type_0.append(refs_type_0_item)

                return refs_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(list[EntityBatchRef] | None | Unset, data)

        refs = _parse_refs(d.pop("refs", UNSET))

        def _parse_requested_limit(data: object) -> int | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(int | None | Unset, data)

        requested_limit = _parse_requested_limit(d.pop("requested_limit", UNSET))

        def _parse_summaries_complete(data: object) -> bool | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(bool | None | Unset, data)

        summaries_complete = _parse_summaries_complete(d.pop("summaries_complete", UNSET))

        def _parse_summary_format(data: object) -> None | TimeseriesSummaryFormat | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                summary_format_type_0 = TimeseriesSummaryFormat.from_dict(data)

                return summary_format_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | TimeseriesSummaryFormat | Unset, data)

        summary_format = _parse_summary_format(d.pop("summary_format", UNSET))

        def _parse_summary_index(data: object) -> None | TimeseriesSnapshotBatchSummaryIndexType0 | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                summary_index_type_0 = TimeseriesSnapshotBatchSummaryIndexType0.from_dict(data)

                return summary_index_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | TimeseriesSnapshotBatchSummaryIndexType0 | Unset, data)

        summary_index = _parse_summary_index(d.pop("summary_index", UNSET))

        def _parse_summary_projection(data: object) -> None | TimeseriesSummaryProjection | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                summary_projection_type_0 = TimeseriesSummaryProjection.from_dict(data)

                return summary_projection_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | TimeseriesSummaryProjection | Unset, data)

        summary_projection = _parse_summary_projection(d.pop("summary_projection", UNSET))

        def _parse_summary_transitions(data: object) -> None | TimeseriesSummaryTransitions | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                summary_transitions_type_0 = TimeseriesSummaryTransitions.from_dict(data)

                return summary_transitions_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | TimeseriesSummaryTransitions | Unset, data)

        summary_transitions = _parse_summary_transitions(d.pop("summary_transitions", UNSET))

        def _parse_summary_window(data: object) -> None | TimeseriesSummaryWindow | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                summary_window_type_0 = TimeseriesSummaryWindow.from_dict(data)

                return summary_window_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | TimeseriesSummaryWindow | Unset, data)

        summary_window = _parse_summary_window(d.pop("summary_window", UNSET))

        timeseries_snapshot_batch = cls(
            items=items,
            as_of=as_of,
            effective_limit=effective_limit,
            has_more=has_more,
            histories_complete=histories_complete,
            next_cursor=next_cursor,
            refs=refs,
            requested_limit=requested_limit,
            summaries_complete=summaries_complete,
            summary_format=summary_format,
            summary_index=summary_index,
            summary_projection=summary_projection,
            summary_transitions=summary_transitions,
            summary_window=summary_window,
        )

        timeseries_snapshot_batch.additional_properties = d
        return timeseries_snapshot_batch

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
