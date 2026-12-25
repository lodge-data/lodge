from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.managed_pipeline_dependency_spec import ManagedPipelineDependencySpec
    from ..models.managed_pipeline_node_spec_config import ManagedPipelineNodeSpecConfig
    from ..models.managed_pipeline_node_spec_position import ManagedPipelineNodeSpecPosition


T = TypeVar("T", bound="ManagedPipelineNodeSpec")


@_attrs_define
class ManagedPipelineNodeSpec:
    """
    Attributes:
        node_key (str):
        node_type (str):
        config (ManagedPipelineNodeSpecConfig | Unset):
        dependencies (list[ManagedPipelineDependencySpec] | Unset):
        display_name (None | str | Unset):
        enabled (bool | Unset):  Default: True.
        position (ManagedPipelineNodeSpecPosition | Unset):
    """

    node_key: str
    node_type: str
    config: ManagedPipelineNodeSpecConfig | Unset = UNSET
    dependencies: list[ManagedPipelineDependencySpec] | Unset = UNSET
    display_name: None | str | Unset = UNSET
    enabled: bool | Unset = True
    position: ManagedPipelineNodeSpecPosition | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        node_key = self.node_key

        node_type = self.node_type

        config: dict[str, Any] | Unset = UNSET
        if not isinstance(self.config, Unset):
            config = self.config.to_dict()

        dependencies: list[dict[str, Any]] | Unset = UNSET
        if not isinstance(self.dependencies, Unset):
            dependencies = []
            for dependencies_item_data in self.dependencies:
                dependencies_item = dependencies_item_data.to_dict()
                dependencies.append(dependencies_item)

        display_name: None | str | Unset
        if isinstance(self.display_name, Unset):
            display_name = UNSET
        else:
            display_name = self.display_name

        enabled = self.enabled

        position: dict[str, Any] | Unset = UNSET
        if not isinstance(self.position, Unset):
            position = self.position.to_dict()

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "node_key": node_key,
                "node_type": node_type,
            }
        )
        if config is not UNSET:
            field_dict["config"] = config
        if dependencies is not UNSET:
            field_dict["dependencies"] = dependencies
        if display_name is not UNSET:
            field_dict["display_name"] = display_name
        if enabled is not UNSET:
            field_dict["enabled"] = enabled
        if position is not UNSET:
            field_dict["position"] = position

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.managed_pipeline_dependency_spec import ManagedPipelineDependencySpec  # noqa: PLC0415
        from ..models.managed_pipeline_node_spec_config import ManagedPipelineNodeSpecConfig  # noqa: PLC0415
        from ..models.managed_pipeline_node_spec_position import ManagedPipelineNodeSpecPosition  # noqa: PLC0415

        d = dict(src_dict)
        node_key = d.pop("node_key")

        node_type = d.pop("node_type")

        _config = d.pop("config", UNSET)
        config: ManagedPipelineNodeSpecConfig | Unset
        if isinstance(_config, Unset):
            config = UNSET
        else:
            config = ManagedPipelineNodeSpecConfig.from_dict(_config)

        _dependencies = d.pop("dependencies", UNSET)
        dependencies: list[ManagedPipelineDependencySpec] | Unset = UNSET
        if _dependencies is not UNSET:
            dependencies = []
            for dependencies_item_data in _dependencies:
                dependencies_item = ManagedPipelineDependencySpec.from_dict(dependencies_item_data)

                dependencies.append(dependencies_item)

        def _parse_display_name(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        display_name = _parse_display_name(d.pop("display_name", UNSET))

        enabled = d.pop("enabled", UNSET)

        _position = d.pop("position", UNSET)
        position: ManagedPipelineNodeSpecPosition | Unset
        if isinstance(_position, Unset):
            position = UNSET
        else:
            position = ManagedPipelineNodeSpecPosition.from_dict(_position)

        managed_pipeline_node_spec = cls(
            node_key=node_key,
            node_type=node_type,
            config=config,
            dependencies=dependencies,
            display_name=display_name,
            enabled=enabled,
            position=position,
        )

        managed_pipeline_node_spec.additional_properties = d
        return managed_pipeline_node_spec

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
