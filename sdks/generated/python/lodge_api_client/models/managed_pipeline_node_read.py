from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

if TYPE_CHECKING:
    from ..models.managed_pipeline_node_read_config import ManagedPipelineNodeReadConfig
    from ..models.managed_pipeline_node_read_dependencies_item import ManagedPipelineNodeReadDependenciesItem
    from ..models.managed_pipeline_node_read_position import ManagedPipelineNodeReadPosition


T = TypeVar("T", bound="ManagedPipelineNodeRead")


@_attrs_define
class ManagedPipelineNodeRead:
    """
    Attributes:
        config (ManagedPipelineNodeReadConfig):
        created_at (datetime.datetime):
        definition_id (UUID):
        dependencies (list[ManagedPipelineNodeReadDependenciesItem]):
        display_name (str):
        enabled (bool):
        id (UUID):
        node_key (str):
        node_type (str):
        position (ManagedPipelineNodeReadPosition):
        project_id (UUID):
        updated_at (datetime.datetime):
    """

    config: ManagedPipelineNodeReadConfig
    created_at: datetime.datetime
    definition_id: UUID
    dependencies: list[ManagedPipelineNodeReadDependenciesItem]
    display_name: str
    enabled: bool
    id: UUID
    node_key: str
    node_type: str
    position: ManagedPipelineNodeReadPosition
    project_id: UUID
    updated_at: datetime.datetime
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        config = self.config.to_dict()

        created_at = self.created_at.isoformat()

        definition_id = str(self.definition_id)

        dependencies = []
        for dependencies_item_data in self.dependencies:
            dependencies_item = dependencies_item_data.to_dict()
            dependencies.append(dependencies_item)

        display_name = self.display_name

        enabled = self.enabled

        id = str(self.id)

        node_key = self.node_key

        node_type = self.node_type

        position = self.position.to_dict()

        project_id = str(self.project_id)

        updated_at = self.updated_at.isoformat()

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "config": config,
                "created_at": created_at,
                "definition_id": definition_id,
                "dependencies": dependencies,
                "display_name": display_name,
                "enabled": enabled,
                "id": id,
                "node_key": node_key,
                "node_type": node_type,
                "position": position,
                "project_id": project_id,
                "updated_at": updated_at,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.managed_pipeline_node_read_config import ManagedPipelineNodeReadConfig  # noqa: PLC0415
        from ..models.managed_pipeline_node_read_dependencies_item import ManagedPipelineNodeReadDependenciesItem  # noqa: PLC0415
        from ..models.managed_pipeline_node_read_position import ManagedPipelineNodeReadPosition  # noqa: PLC0415

        d = dict(src_dict)
        config = ManagedPipelineNodeReadConfig.from_dict(d.pop("config"))

        created_at = datetime.datetime.fromisoformat(d.pop("created_at"))

        definition_id = UUID(d.pop("definition_id"))

        dependencies = []
        _dependencies = d.pop("dependencies")
        for dependencies_item_data in _dependencies:
            dependencies_item = ManagedPipelineNodeReadDependenciesItem.from_dict(dependencies_item_data)

            dependencies.append(dependencies_item)

        display_name = d.pop("display_name")

        enabled = d.pop("enabled")

        id = UUID(d.pop("id"))

        node_key = d.pop("node_key")

        node_type = d.pop("node_type")

        position = ManagedPipelineNodeReadPosition.from_dict(d.pop("position"))

        project_id = UUID(d.pop("project_id"))

        updated_at = datetime.datetime.fromisoformat(d.pop("updated_at"))

        managed_pipeline_node_read = cls(
            config=config,
            created_at=created_at,
            definition_id=definition_id,
            dependencies=dependencies,
            display_name=display_name,
            enabled=enabled,
            id=id,
            node_key=node_key,
            node_type=node_type,
            position=position,
            project_id=project_id,
            updated_at=updated_at,
        )

        managed_pipeline_node_read.additional_properties = d
        return managed_pipeline_node_read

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
