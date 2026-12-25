from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast

from attrs import define as _attrs_define

from ..models.history_summary_projection_measures_item import HistorySummaryProjectionMeasuresItem
from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.summary_transitions import SummaryTransitions


T = TypeVar("T", bound="HistorySummaryProjection")


@_attrs_define
class HistorySummaryProjection:
    """Declarative bounded aggregates over a complete cohort projection.

    Attributes:
        measures (list[HistorySummaryProjectionMeasuresItem] | Unset):
        transitions (None | SummaryTransitions | Unset):
    """

    measures: list[HistorySummaryProjectionMeasuresItem] | Unset = UNSET
    transitions: None | SummaryTransitions | Unset = UNSET

    def to_dict(self) -> dict[str, Any]:
        from ..models.summary_transitions import SummaryTransitions  # noqa: PLC0415

        measures: list[str] | Unset = UNSET
        if not isinstance(self.measures, Unset):
            measures = []
            for measures_item_data in self.measures:
                measures_item = measures_item_data.value
                measures.append(measures_item)

        transitions: dict[str, Any] | None | Unset
        if isinstance(self.transitions, Unset):
            transitions = UNSET
        elif isinstance(self.transitions, SummaryTransitions):
            transitions = self.transitions.to_dict()
        else:
            transitions = self.transitions

        field_dict: dict[str, Any] = {}

        field_dict.update({})
        if measures is not UNSET:
            field_dict["measures"] = measures
        if transitions is not UNSET:
            field_dict["transitions"] = transitions

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.summary_transitions import SummaryTransitions  # noqa: PLC0415

        d = dict(src_dict)
        _measures = d.pop("measures", UNSET)
        measures: list[HistorySummaryProjectionMeasuresItem] | Unset = UNSET
        if _measures is not UNSET:
            measures = []
            for measures_item_data in _measures:
                measures_item = HistorySummaryProjectionMeasuresItem(measures_item_data)

                measures.append(measures_item)

        def _parse_transitions(data: object) -> None | SummaryTransitions | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                if not isinstance(data, dict) or set(data) - {
                    "count_by",
                    "cursor",
                    "dimension",
                    "limit",
                    "order_by",
                    "rows",
                    "sequence",
                    "values",
                }:
                    raise TypeError("Unexpected fields in closed response")
                if "count_by" in data:
                    field_value = data["count_by"]
                    if type(field_value) not in [list]:
                        raise TypeError("Invalid response field type")
                if "cursor" in data:
                    field_value = data["cursor"]
                    if type(field_value) not in [str, type(None)]:
                        raise TypeError("Invalid response field type")
                if "dimension" not in data:
                    raise TypeError("Missing required response field")
                if "dimension" in data:
                    field_value = data["dimension"]
                    if type(field_value) not in [str]:
                        raise TypeError("Invalid response field type")
                if "limit" in data:
                    field_value = data["limit"]
                    if type(field_value) not in [int]:
                        raise TypeError("Invalid response field type")
                if "order_by" in data:
                    field_value = data["order_by"]
                    if type(field_value) not in [str]:
                        raise TypeError("Invalid response field type")
                if "rows" in data:
                    field_value = data["rows"]
                    if type(field_value) not in [str]:
                        raise TypeError("Invalid response field type")
                if "sequence" in data:
                    field_value = data["sequence"]
                    pass
                if "values" in data:
                    field_value = data["values"]
                    if type(field_value) not in [list]:
                        raise TypeError("Invalid response field type")

                transitions_type_0 = SummaryTransitions.from_dict(data)

                return transitions_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | SummaryTransitions | Unset, data)

        transitions = _parse_transitions(d.pop("transitions", UNSET))

        history_summary_projection = cls(
            measures=measures,
            transitions=transitions,
        )

        return history_summary_projection
