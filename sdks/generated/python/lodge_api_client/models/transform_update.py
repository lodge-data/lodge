from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.transform_update_inputs_type_0_item import TransformUpdateInputsType0Item
    from ..models.transform_update_operation_config_type_0 import TransformUpdateOperationConfigType0


T = TypeVar("T", bound="TransformUpdate")


@_attrs_define
class TransformUpdate:
    """Partial-update payload.

    Attributes:
        auto_rerun_on_upstream (bool | None | Unset):
        description (None | str | Unset):
        display_name (None | str | Unset):
        inputs (list[TransformUpdateInputsType0Item] | None | Unset):
        operation_config (None | TransformUpdateOperationConfigType0 | Unset):
        operation_kind (None | str | Unset):
        schedule_cron (None | str | Unset):
        source_code (None | str | Unset):
    """

    auto_rerun_on_upstream: bool | None | Unset = UNSET
    description: None | str | Unset = UNSET
    display_name: None | str | Unset = UNSET
    inputs: list[TransformUpdateInputsType0Item] | None | Unset = UNSET
    operation_config: None | TransformUpdateOperationConfigType0 | Unset = UNSET
    operation_kind: None | str | Unset = UNSET
    schedule_cron: None | str | Unset = UNSET
    source_code: None | str | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        from ..models.transform_update_operation_config_type_0 import TransformUpdateOperationConfigType0  # noqa: PLC0415

        auto_rerun_on_upstream: bool | None | Unset
        if isinstance(self.auto_rerun_on_upstream, Unset):
            auto_rerun_on_upstream = UNSET
        else:
            auto_rerun_on_upstream = self.auto_rerun_on_upstream

        description: None | str | Unset
        if isinstance(self.description, Unset):
            description = UNSET
        else:
            description = self.description

        display_name: None | str | Unset
        if isinstance(self.display_name, Unset):
            display_name = UNSET
        else:
            display_name = self.display_name

        inputs: list[dict[str, Any]] | None | Unset
        if isinstance(self.inputs, Unset):
            inputs = UNSET
        elif isinstance(self.inputs, list):
            inputs = []
            for inputs_type_0_item_data in self.inputs:
                inputs_type_0_item = inputs_type_0_item_data.to_dict()
                inputs.append(inputs_type_0_item)

        else:
            inputs = self.inputs

        operation_config: dict[str, Any] | None | Unset
        if isinstance(self.operation_config, Unset):
            operation_config = UNSET
        elif isinstance(self.operation_config, TransformUpdateOperationConfigType0):
            operation_config = self.operation_config.to_dict()
        else:
            operation_config = self.operation_config

        operation_kind: None | str | Unset
        if isinstance(self.operation_kind, Unset):
            operation_kind = UNSET
        else:
            operation_kind = self.operation_kind

        schedule_cron: None | str | Unset
        if isinstance(self.schedule_cron, Unset):
            schedule_cron = UNSET
        else:
            schedule_cron = self.schedule_cron

        source_code: None | str | Unset
        if isinstance(self.source_code, Unset):
            source_code = UNSET
        else:
            source_code = self.source_code

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update({})
        if auto_rerun_on_upstream is not UNSET:
            field_dict["auto_rerun_on_upstream"] = auto_rerun_on_upstream
        if description is not UNSET:
            field_dict["description"] = description
        if display_name is not UNSET:
            field_dict["display_name"] = display_name
        if inputs is not UNSET:
            field_dict["inputs"] = inputs
        if operation_config is not UNSET:
            field_dict["operation_config"] = operation_config
        if operation_kind is not UNSET:
            field_dict["operation_kind"] = operation_kind
        if schedule_cron is not UNSET:
            field_dict["schedule_cron"] = schedule_cron
        if source_code is not UNSET:
            field_dict["source_code"] = source_code

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.transform_update_inputs_type_0_item import TransformUpdateInputsType0Item  # noqa: PLC0415
        from ..models.transform_update_operation_config_type_0 import TransformUpdateOperationConfigType0  # noqa: PLC0415

        d = dict(src_dict)

        def _parse_auto_rerun_on_upstream(data: object) -> bool | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(bool | None | Unset, data)

        auto_rerun_on_upstream = _parse_auto_rerun_on_upstream(d.pop("auto_rerun_on_upstream", UNSET))

        def _parse_description(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        description = _parse_description(d.pop("description", UNSET))

        def _parse_display_name(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        display_name = _parse_display_name(d.pop("display_name", UNSET))

        def _parse_inputs(data: object) -> list[TransformUpdateInputsType0Item] | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, list):
                    raise TypeError()
                inputs_type_0 = []
                _inputs_type_0 = data
                for inputs_type_0_item_data in _inputs_type_0:
                    inputs_type_0_item = TransformUpdateInputsType0Item.from_dict(inputs_type_0_item_data)

                    inputs_type_0.append(inputs_type_0_item)

                return inputs_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(list[TransformUpdateInputsType0Item] | None | Unset, data)

        inputs = _parse_inputs(d.pop("inputs", UNSET))

        def _parse_operation_config(data: object) -> None | TransformUpdateOperationConfigType0 | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                operation_config_type_0 = TransformUpdateOperationConfigType0.from_dict(data)

                return operation_config_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | TransformUpdateOperationConfigType0 | Unset, data)

        operation_config = _parse_operation_config(d.pop("operation_config", UNSET))

        def _parse_operation_kind(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        operation_kind = _parse_operation_kind(d.pop("operation_kind", UNSET))

        def _parse_schedule_cron(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        schedule_cron = _parse_schedule_cron(d.pop("schedule_cron", UNSET))

        def _parse_source_code(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        source_code = _parse_source_code(d.pop("source_code", UNSET))

        transform_update = cls(
            auto_rerun_on_upstream=auto_rerun_on_upstream,
            description=description,
            display_name=display_name,
            inputs=inputs,
            operation_config=operation_config,
            operation_kind=operation_kind,
            schedule_cron=schedule_cron,
            source_code=source_code,
        )

        transform_update.additional_properties = d
        return transform_update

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
