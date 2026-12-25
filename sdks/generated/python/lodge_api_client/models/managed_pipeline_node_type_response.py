from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.managed_pipeline_node_type_response_default_config import ManagedPipelineNodeTypeResponseDefaultConfig
    from ..models.managed_pipeline_node_type_response_draft_config_schema import (
        ManagedPipelineNodeTypeResponseDraftConfigSchema,
    )
    from ..models.managed_pipeline_node_type_response_input_ports_item import (
        ManagedPipelineNodeTypeResponseInputPortsItem,
    )
    from ..models.managed_pipeline_node_type_response_output_ports_item import (
        ManagedPipelineNodeTypeResponseOutputPortsItem,
    )


T = TypeVar("T", bound="ManagedPipelineNodeTypeResponse")


@_attrs_define
class ManagedPipelineNodeTypeResponse:
    """
    Attributes:
        category (str):
        color (str):
        default_config (ManagedPipelineNodeTypeResponseDefaultConfig):
        description (str):
        draft_config_schema (ManagedPipelineNodeTypeResponseDraftConfigSchema):
        emitted_events (list[str]):
        executable_required_config (list[str]):
        icon (str):
        input_ports (list[ManagedPipelineNodeTypeResponseInputPortsItem]):
        key (str):
        label (str):
        materialized_asset_kinds (list[str]):
        node_type (str):
        optional_config (list[str]):
        output_ports (list[ManagedPipelineNodeTypeResponseOutputPortsItem]):
        progress_events (list[str]):
        run_scopes (list[str]):
        concrete_type (None | str | Unset):
        runtime_handler (None | str | Unset):
    """

    category: str
    color: str
    default_config: ManagedPipelineNodeTypeResponseDefaultConfig
    description: str
    draft_config_schema: ManagedPipelineNodeTypeResponseDraftConfigSchema
    emitted_events: list[str]
    executable_required_config: list[str]
    icon: str
    input_ports: list[ManagedPipelineNodeTypeResponseInputPortsItem]
    key: str
    label: str
    materialized_asset_kinds: list[str]
    node_type: str
    optional_config: list[str]
    output_ports: list[ManagedPipelineNodeTypeResponseOutputPortsItem]
    progress_events: list[str]
    run_scopes: list[str]
    concrete_type: None | str | Unset = UNSET
    runtime_handler: None | str | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        category = self.category

        color = self.color

        default_config = self.default_config.to_dict()

        description = self.description

        draft_config_schema = self.draft_config_schema.to_dict()

        emitted_events = self.emitted_events

        executable_required_config = self.executable_required_config

        icon = self.icon

        input_ports = []
        for input_ports_item_data in self.input_ports:
            input_ports_item = input_ports_item_data.to_dict()
            input_ports.append(input_ports_item)

        key = self.key

        label = self.label

        materialized_asset_kinds = self.materialized_asset_kinds

        node_type = self.node_type

        optional_config = self.optional_config

        output_ports = []
        for output_ports_item_data in self.output_ports:
            output_ports_item = output_ports_item_data.to_dict()
            output_ports.append(output_ports_item)

        progress_events = self.progress_events

        run_scopes = self.run_scopes

        concrete_type: None | str | Unset
        if isinstance(self.concrete_type, Unset):
            concrete_type = UNSET
        else:
            concrete_type = self.concrete_type

        runtime_handler: None | str | Unset
        if isinstance(self.runtime_handler, Unset):
            runtime_handler = UNSET
        else:
            runtime_handler = self.runtime_handler

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "category": category,
                "color": color,
                "default_config": default_config,
                "description": description,
                "draft_config_schema": draft_config_schema,
                "emitted_events": emitted_events,
                "executable_required_config": executable_required_config,
                "icon": icon,
                "input_ports": input_ports,
                "key": key,
                "label": label,
                "materialized_asset_kinds": materialized_asset_kinds,
                "node_type": node_type,
                "optional_config": optional_config,
                "output_ports": output_ports,
                "progress_events": progress_events,
                "run_scopes": run_scopes,
            }
        )
        if concrete_type is not UNSET:
            field_dict["concrete_type"] = concrete_type
        if runtime_handler is not UNSET:
            field_dict["runtime_handler"] = runtime_handler

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.managed_pipeline_node_type_response_default_config import (
            ManagedPipelineNodeTypeResponseDefaultConfig,  # noqa: PLC0415
        )
        from ..models.managed_pipeline_node_type_response_draft_config_schema import (
            ManagedPipelineNodeTypeResponseDraftConfigSchema,  # noqa: PLC0415
        )
        from ..models.managed_pipeline_node_type_response_input_ports_item import (
            ManagedPipelineNodeTypeResponseInputPortsItem,  # noqa: PLC0415
        )
        from ..models.managed_pipeline_node_type_response_output_ports_item import (
            ManagedPipelineNodeTypeResponseOutputPortsItem,  # noqa: PLC0415
        )

        d = dict(src_dict)
        category = d.pop("category")

        color = d.pop("color")

        default_config = ManagedPipelineNodeTypeResponseDefaultConfig.from_dict(d.pop("default_config"))

        description = d.pop("description")

        draft_config_schema = ManagedPipelineNodeTypeResponseDraftConfigSchema.from_dict(d.pop("draft_config_schema"))

        emitted_events = cast(list[str], d.pop("emitted_events"))

        executable_required_config = cast(list[str], d.pop("executable_required_config"))

        icon = d.pop("icon")

        input_ports = []
        _input_ports = d.pop("input_ports")
        for input_ports_item_data in _input_ports:
            input_ports_item = ManagedPipelineNodeTypeResponseInputPortsItem.from_dict(input_ports_item_data)

            input_ports.append(input_ports_item)

        key = d.pop("key")

        label = d.pop("label")

        materialized_asset_kinds = cast(list[str], d.pop("materialized_asset_kinds"))

        node_type = d.pop("node_type")

        optional_config = cast(list[str], d.pop("optional_config"))

        output_ports = []
        _output_ports = d.pop("output_ports")
        for output_ports_item_data in _output_ports:
            output_ports_item = ManagedPipelineNodeTypeResponseOutputPortsItem.from_dict(output_ports_item_data)

            output_ports.append(output_ports_item)

        progress_events = cast(list[str], d.pop("progress_events"))

        run_scopes = cast(list[str], d.pop("run_scopes"))

        def _parse_concrete_type(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        concrete_type = _parse_concrete_type(d.pop("concrete_type", UNSET))

        def _parse_runtime_handler(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        runtime_handler = _parse_runtime_handler(d.pop("runtime_handler", UNSET))

        managed_pipeline_node_type_response = cls(
            category=category,
            color=color,
            default_config=default_config,
            description=description,
            draft_config_schema=draft_config_schema,
            emitted_events=emitted_events,
            executable_required_config=executable_required_config,
            icon=icon,
            input_ports=input_ports,
            key=key,
            label=label,
            materialized_asset_kinds=materialized_asset_kinds,
            node_type=node_type,
            optional_config=optional_config,
            output_ports=output_ports,
            progress_events=progress_events,
            run_scopes=run_scopes,
            concrete_type=concrete_type,
            runtime_handler=runtime_handler,
        )

        managed_pipeline_node_type_response.additional_properties = d
        return managed_pipeline_node_type_response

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
