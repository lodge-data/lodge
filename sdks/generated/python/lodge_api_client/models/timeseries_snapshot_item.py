from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.entity_row import EntityRow
    from ..models.timeseries_snapshot_item_histories_type_0 import TimeseriesSnapshotItemHistoriesType0
    from ..models.timeseries_snapshot_value import TimeseriesSnapshotValue
    from ..models.timeseries_summary import TimeseriesSummary


T = TypeVar("T", bound="TimeseriesSnapshotItem")


@_attrs_define
class TimeseriesSnapshotItem:
    """
    Attributes:
        entity_id (UUID):
        entity (EntityRow | None | Unset): Cohort requests: the entity row.
        histories (None | TimeseriesSnapshotItemHistoriesType0 | Unset): With include_history: point lists keyed by
            property name; a withheld unreadable properties are absent.
        summaries (list[list[Any] | TimeseriesSummary] | None | Unset): With history_summary: objects, or positional
            arrays in compact format.
        values (list[TimeseriesSnapshotValue] | Unset): Empty for unreadable entities or include_snapshot=false.
    """

    entity_id: UUID
    entity: EntityRow | None | Unset = UNSET
    histories: None | TimeseriesSnapshotItemHistoriesType0 | Unset = UNSET
    summaries: list[list[Any] | TimeseriesSummary] | None | Unset = UNSET
    values: list[TimeseriesSnapshotValue] | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        from ..models.entity_row import EntityRow  # noqa: PLC0415
        from ..models.timeseries_snapshot_item_histories_type_0 import TimeseriesSnapshotItemHistoriesType0  # noqa: PLC0415
        from ..models.timeseries_summary import TimeseriesSummary  # noqa: PLC0415

        entity_id = str(self.entity_id)

        entity: dict[str, Any] | None | Unset
        if isinstance(self.entity, Unset):
            entity = UNSET
        elif isinstance(self.entity, EntityRow):
            entity = self.entity.to_dict()
        else:
            entity = self.entity

        histories: dict[str, Any] | None | Unset
        if isinstance(self.histories, Unset):
            histories = UNSET
        elif isinstance(self.histories, TimeseriesSnapshotItemHistoriesType0):
            histories = self.histories.to_dict()
        else:
            histories = self.histories

        summaries: list[dict[str, Any] | list[Any]] | None | Unset
        if isinstance(self.summaries, Unset):
            summaries = UNSET
        elif isinstance(self.summaries, list):
            summaries = []
            for summaries_type_0_item_data in self.summaries:
                summaries_type_0_item: dict[str, Any] | list[Any]
                if isinstance(summaries_type_0_item_data, TimeseriesSummary):
                    summaries_type_0_item = summaries_type_0_item_data.to_dict()
                else:
                    summaries_type_0_item = summaries_type_0_item_data

                summaries.append(summaries_type_0_item)

        else:
            summaries = self.summaries

        values: list[dict[str, Any]] | Unset = UNSET
        if not isinstance(self.values, Unset):
            values = []
            for values_item_data in self.values:
                values_item = values_item_data.to_dict()
                values.append(values_item)

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "entity_id": entity_id,
            }
        )
        if entity is not UNSET:
            field_dict["entity"] = entity
        if histories is not UNSET:
            field_dict["histories"] = histories
        if summaries is not UNSET:
            field_dict["summaries"] = summaries
        if values is not UNSET:
            field_dict["values"] = values

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.entity_row import EntityRow  # noqa: PLC0415
        from ..models.timeseries_snapshot_item_histories_type_0 import TimeseriesSnapshotItemHistoriesType0  # noqa: PLC0415
        from ..models.timeseries_snapshot_value import TimeseriesSnapshotValue  # noqa: PLC0415
        from ..models.timeseries_summary import TimeseriesSummary  # noqa: PLC0415

        d = dict(src_dict)
        entity_id = UUID(d.pop("entity_id"))

        def _parse_entity(data: object) -> EntityRow | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                entity_type_0 = EntityRow.from_dict(data)

                return entity_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(EntityRow | None | Unset, data)

        entity = _parse_entity(d.pop("entity", UNSET))

        def _parse_histories(data: object) -> None | TimeseriesSnapshotItemHistoriesType0 | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                histories_type_0 = TimeseriesSnapshotItemHistoriesType0.from_dict(data)

                return histories_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | TimeseriesSnapshotItemHistoriesType0 | Unset, data)

        histories = _parse_histories(d.pop("histories", UNSET))

        def _parse_summaries(data: object) -> list[list[Any] | TimeseriesSummary] | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, list):
                    raise TypeError()
                summaries_type_0 = []
                _summaries_type_0 = data
                for summaries_type_0_item_data in _summaries_type_0:

                    def _parse_summaries_type_0_item(data: object) -> list[Any] | TimeseriesSummary:
                        try:
                            if not isinstance(data, dict):
                                raise TypeError()
                            summaries_type_0_item_type_0 = TimeseriesSummary.from_dict(data)

                            return summaries_type_0_item_type_0
                        except (TypeError, ValueError, AttributeError, KeyError):
                            pass
                        if not isinstance(data, list):
                            raise TypeError()
                        summaries_type_0_item_type_1 = cast(list[Any], data)

                        return summaries_type_0_item_type_1

                    summaries_type_0_item = _parse_summaries_type_0_item(summaries_type_0_item_data)

                    summaries_type_0.append(summaries_type_0_item)

                return summaries_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(list[list[Any] | TimeseriesSummary] | None | Unset, data)

        summaries = _parse_summaries(d.pop("summaries", UNSET))

        _values = d.pop("values", UNSET)
        values: list[TimeseriesSnapshotValue] | Unset = UNSET
        if _values is not UNSET:
            values = []
            for values_item_data in _values:
                values_item = TimeseriesSnapshotValue.from_dict(values_item_data)

                values.append(values_item)

        timeseries_snapshot_item = cls(
            entity_id=entity_id,
            entity=entity,
            histories=histories,
            summaries=summaries,
            values=values,
        )

        timeseries_snapshot_item.additional_properties = d
        return timeseries_snapshot_item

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
