from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.transform_create_inputs_item import TransformCreateInputsItem
    from ..models.transform_create_operation_config import TransformCreateOperationConfig


T = TypeVar("T", bound="TransformCreate")


@_attrs_define
class TransformCreate:
    """
    Attributes:
        display_name (str):
        kind (str):
        project_id (UUID):
        auto_rerun_on_upstream (bool | Unset):  Default: False.
        description (None | str | Unset):
        inputs (list[TransformCreateInputsItem] | Unset):
        operation_config (TransformCreateOperationConfig | Unset):
        operation_kind (str | Unset):  Default: 'code'.
        schedule_cron (None | str | Unset):
        source_code (str | Unset):  Default: ''.
    """

    display_name: str
    kind: str
    project_id: UUID
    auto_rerun_on_upstream: bool | Unset = False
    description: None | str | Unset = UNSET
    inputs: list[TransformCreateInputsItem] | Unset = UNSET
    operation_config: TransformCreateOperationConfig | Unset = UNSET
    operation_kind: str | Unset = "code"
    schedule_cron: None | str | Unset = UNSET
    source_code: str | Unset = ""
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        display_name = self.display_name

        kind = self.kind

        project_id = str(self.project_id)

        auto_rerun_on_upstream = self.auto_rerun_on_upstream

        description: None | str | Unset
        if isinstance(self.description, Unset):
            description = UNSET
        else:
            description = self.description

        inputs: list[dict[str, Any]] | Unset = UNSET
        if not isinstance(self.inputs, Unset):
            inputs = []
            for inputs_item_data in self.inputs:
                inputs_item = inputs_item_data.to_dict()
                inputs.append(inputs_item)

        operation_config: dict[str, Any] | Unset = UNSET
        if not isinstance(self.operation_config, Unset):
            operation_config = self.operation_config.to_dict()

        operation_kind = self.operation_kind

        schedule_cron: None | str | Unset
        if isinstance(self.schedule_cron, Unset):
            schedule_cron = UNSET
        else:
            schedule_cron = self.schedule_cron

        source_code = self.source_code

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "display_name": display_name,
                "kind": kind,
                "project_id": project_id,
            }
        )
        if auto_rerun_on_upstream is not UNSET:
            field_dict["auto_rerun_on_upstream"] = auto_rerun_on_upstream
        if description is not UNSET:
            field_dict["description"] = description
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
        from ..models.transform_create_inputs_item import TransformCreateInputsItem  # noqa: PLC0415
        from ..models.transform_create_operation_config import TransformCreateOperationConfig  # noqa: PLC0415

        d = dict(src_dict)
        display_name = d.pop("display_name")

        kind = d.pop("kind")

        project_id = UUID(d.pop("project_id"))

        auto_rerun_on_upstream = d.pop("auto_rerun_on_upstream", UNSET)

        def _parse_description(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        description = _parse_description(d.pop("description", UNSET))

        _inputs = d.pop("inputs", UNSET)
        inputs: list[TransformCreateInputsItem] | Unset = UNSET
        if _inputs is not UNSET:
            inputs = []
            for inputs_item_data in _inputs:
                inputs_item = TransformCreateInputsItem.from_dict(inputs_item_data)

                inputs.append(inputs_item)

        _operation_config = d.pop("operation_config", UNSET)
        operation_config: TransformCreateOperationConfig | Unset
        if isinstance(_operation_config, Unset):
            operation_config = UNSET
        else:
            operation_config = TransformCreateOperationConfig.from_dict(_operation_config)

        operation_kind = d.pop("operation_kind", UNSET)

        def _parse_schedule_cron(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        schedule_cron = _parse_schedule_cron(d.pop("schedule_cron", UNSET))

        source_code = d.pop("source_code", UNSET)

        transform_create = cls(
            display_name=display_name,
            kind=kind,
            project_id=project_id,
            auto_rerun_on_upstream=auto_rerun_on_upstream,
            description=description,
            inputs=inputs,
            operation_config=operation_config,
            operation_kind=operation_kind,
            schedule_cron=schedule_cron,
            source_code=source_code,
        )

        transform_create.additional_properties = d
        return transform_create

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
