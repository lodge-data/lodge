from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

if TYPE_CHECKING:
    from ..models.computed_value_changed_input import ComputedValueChangedInput
    from ..models.computed_value_operation_rerun import ComputedValueOperationRerun
    from ..models.computed_value_pipeline_rerun import ComputedValuePipelineRerun
    from ..models.computed_value_producer import ComputedValueProducer


T = TypeVar("T", bound="ComputedValue")


@_attrs_define
class ComputedValue:
    """
    Attributes:
        changed_inputs (list[ComputedValueChangedInput]):
        computed_at (datetime.datetime | None):
        input_count (int):
        inputs_recorded (bool): False when the run recorded no inputs, so staleness is unknown.
        producer (ComputedValueProducer): The run that wrote the value.
        property_name (str):
        rerun (ComputedValueOperationRerun | ComputedValuePipelineRerun | None): How to produce the value again, when
            Lodge still knows.
        stale (bool):
    """

    changed_inputs: list[ComputedValueChangedInput]
    computed_at: datetime.datetime | None
    input_count: int
    inputs_recorded: bool
    producer: ComputedValueProducer
    property_name: str
    rerun: ComputedValueOperationRerun | ComputedValuePipelineRerun | None
    stale: bool
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        from ..models.computed_value_operation_rerun import ComputedValueOperationRerun  # noqa: PLC0415
        from ..models.computed_value_pipeline_rerun import ComputedValuePipelineRerun  # noqa: PLC0415

        changed_inputs = []
        for changed_inputs_item_data in self.changed_inputs:
            changed_inputs_item = changed_inputs_item_data.to_dict()
            changed_inputs.append(changed_inputs_item)

        computed_at: None | str
        if isinstance(self.computed_at, datetime.datetime):
            computed_at = self.computed_at.isoformat()
        else:
            computed_at = self.computed_at

        input_count = self.input_count

        inputs_recorded = self.inputs_recorded

        producer = self.producer.to_dict()

        property_name = self.property_name

        rerun: dict[str, Any] | None
        if isinstance(self.rerun, ComputedValueOperationRerun):
            rerun = self.rerun.to_dict()
        elif isinstance(self.rerun, ComputedValuePipelineRerun):
            rerun = self.rerun.to_dict()
        else:
            rerun = self.rerun

        stale = self.stale

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "changed_inputs": changed_inputs,
                "computed_at": computed_at,
                "input_count": input_count,
                "inputs_recorded": inputs_recorded,
                "producer": producer,
                "property_name": property_name,
                "rerun": rerun,
                "stale": stale,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.computed_value_changed_input import ComputedValueChangedInput  # noqa: PLC0415
        from ..models.computed_value_operation_rerun import ComputedValueOperationRerun  # noqa: PLC0415
        from ..models.computed_value_pipeline_rerun import ComputedValuePipelineRerun  # noqa: PLC0415
        from ..models.computed_value_producer import ComputedValueProducer  # noqa: PLC0415

        d = dict(src_dict)
        changed_inputs = []
        _changed_inputs = d.pop("changed_inputs")
        for changed_inputs_item_data in _changed_inputs:
            changed_inputs_item = ComputedValueChangedInput.from_dict(changed_inputs_item_data)

            changed_inputs.append(changed_inputs_item)

        def _parse_computed_at(data: object) -> datetime.datetime | None:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                computed_at_type_0 = datetime.datetime.fromisoformat(data)

                return computed_at_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None, data)

        computed_at = _parse_computed_at(d.pop("computed_at"))

        input_count = d.pop("input_count")

        inputs_recorded = d.pop("inputs_recorded")

        producer = ComputedValueProducer.from_dict(d.pop("producer"))

        property_name = d.pop("property_name")

        def _parse_rerun(data: object) -> ComputedValueOperationRerun | ComputedValuePipelineRerun | None:
            if data is None:
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                if not isinstance(data, dict) or set(data) - {
                    "kind",
                    "operation_type_id",
                    "operation_type_label",
                    "operation_type_name",
                    "parameters",
                    "target_entity_id",
                }:
                    raise TypeError("Unexpected fields in closed response")
                if "kind" not in data:
                    raise TypeError("Missing required response field")
                if "kind" in data:
                    field_value = data["kind"]
                    if type(field_value) is not str or field_value != "operation_run":
                        raise ValueError("Response field does not match its literal")
                if "operation_type_id" not in data:
                    raise TypeError("Missing required response field")
                if "operation_type_id" in data:
                    field_value = data["operation_type_id"]
                    if type(field_value) not in [str]:
                        raise TypeError("Invalid response field type")
                if "operation_type_label" not in data:
                    raise TypeError("Missing required response field")
                if "operation_type_label" in data:
                    field_value = data["operation_type_label"]
                    if type(field_value) not in [str]:
                        raise TypeError("Invalid response field type")
                if "operation_type_name" not in data:
                    raise TypeError("Missing required response field")
                if "operation_type_name" in data:
                    field_value = data["operation_type_name"]
                    if type(field_value) not in [str]:
                        raise TypeError("Invalid response field type")
                if "parameters" in data:
                    field_value = data["parameters"]
                    if type(field_value) not in [dict, type(None)]:
                        raise TypeError("Invalid response field type")
                if "target_entity_id" not in data:
                    raise TypeError("Missing required response field")
                if "target_entity_id" in data:
                    field_value = data["target_entity_id"]
                    if type(field_value) not in [str]:
                        raise TypeError("Invalid response field type")

                rerun_type_0_type_0 = ComputedValueOperationRerun.from_dict(data)

                return rerun_type_0_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                if not isinstance(data, dict) or set(data) - {
                    "definition_id",
                    "kind",
                    "node_key",
                }:
                    raise TypeError("Unexpected fields in closed response")
                if "definition_id" not in data:
                    raise TypeError("Missing required response field")
                if "definition_id" in data:
                    field_value = data["definition_id"]
                    if type(field_value) not in [str]:
                        raise TypeError("Invalid response field type")
                if "kind" not in data:
                    raise TypeError("Missing required response field")
                if "kind" in data:
                    field_value = data["kind"]
                    if type(field_value) is not str or field_value != "pipeline_run":
                        raise ValueError("Response field does not match its literal")
                if "node_key" not in data:
                    raise TypeError("Missing required response field")
                if "node_key" in data:
                    field_value = data["node_key"]
                    if type(field_value) not in [str, type(None)]:
                        raise TypeError("Invalid response field type")

                rerun_type_0_type_1 = ComputedValuePipelineRerun.from_dict(data)

                return rerun_type_0_type_1
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(ComputedValueOperationRerun | ComputedValuePipelineRerun | None, data)

        rerun = _parse_rerun(d.pop("rerun"))

        stale = d.pop("stale")

        computed_value = cls(
            changed_inputs=changed_inputs,
            computed_at=computed_at,
            input_count=input_count,
            inputs_recorded=inputs_recorded,
            producer=producer,
            property_name=property_name,
            rerun=rerun,
            stale=stale,
        )

        computed_value.additional_properties = d
        return computed_value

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
