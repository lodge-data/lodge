from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

if TYPE_CHECKING:
    from ..models.model_asset_read_input_schema import ModelAssetReadInputSchema
    from ..models.model_asset_read_output_schema import ModelAssetReadOutputSchema
    from ..models.model_asset_read_release_policy import ModelAssetReadReleasePolicy
    from ..models.model_asset_read_training_spec import ModelAssetReadTrainingSpec


T = TypeVar("T", bound="ModelAssetRead")


@_attrs_define
class ModelAssetRead:
    """
    Attributes:
        config_version (int):
        created_at (datetime.datetime):
        description (None | str):
        entity_key_column (None | str):
        event_time_column (None | str):
        id (UUID):
        input_schema (ModelAssetReadInputSchema):
        name (str):
        output_schema (ModelAssetReadOutputSchema):
        project_branch_id (None | UUID):
        project_id (UUID):
        release_policy (ModelAssetReadReleasePolicy):
        target_column (None | str):
        task_type (str):
        tenant_id (None | UUID):
        training_spec (ModelAssetReadTrainingSpec):
        updated_at (datetime.datetime):
    """

    config_version: int
    created_at: datetime.datetime
    description: None | str
    entity_key_column: None | str
    event_time_column: None | str
    id: UUID
    input_schema: ModelAssetReadInputSchema
    name: str
    output_schema: ModelAssetReadOutputSchema
    project_branch_id: None | UUID
    project_id: UUID
    release_policy: ModelAssetReadReleasePolicy
    target_column: None | str
    task_type: str
    tenant_id: None | UUID
    training_spec: ModelAssetReadTrainingSpec
    updated_at: datetime.datetime
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        config_version = self.config_version

        created_at = self.created_at.isoformat()

        description: None | str
        description = self.description

        entity_key_column: None | str
        entity_key_column = self.entity_key_column

        event_time_column: None | str
        event_time_column = self.event_time_column

        id = str(self.id)

        input_schema = self.input_schema.to_dict()

        name = self.name

        output_schema = self.output_schema.to_dict()

        project_branch_id: None | str
        if isinstance(self.project_branch_id, UUID):
            project_branch_id = str(self.project_branch_id)
        else:
            project_branch_id = self.project_branch_id

        project_id = str(self.project_id)

        release_policy = self.release_policy.to_dict()

        target_column: None | str
        target_column = self.target_column

        task_type = self.task_type

        tenant_id: None | str
        if isinstance(self.tenant_id, UUID):
            tenant_id = str(self.tenant_id)
        else:
            tenant_id = self.tenant_id

        training_spec = self.training_spec.to_dict()

        updated_at = self.updated_at.isoformat()

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "config_version": config_version,
                "created_at": created_at,
                "description": description,
                "entity_key_column": entity_key_column,
                "event_time_column": event_time_column,
                "id": id,
                "input_schema": input_schema,
                "name": name,
                "output_schema": output_schema,
                "project_branch_id": project_branch_id,
                "project_id": project_id,
                "release_policy": release_policy,
                "target_column": target_column,
                "task_type": task_type,
                "tenant_id": tenant_id,
                "training_spec": training_spec,
                "updated_at": updated_at,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.model_asset_read_input_schema import ModelAssetReadInputSchema  # noqa: PLC0415
        from ..models.model_asset_read_output_schema import ModelAssetReadOutputSchema  # noqa: PLC0415
        from ..models.model_asset_read_release_policy import ModelAssetReadReleasePolicy  # noqa: PLC0415
        from ..models.model_asset_read_training_spec import ModelAssetReadTrainingSpec  # noqa: PLC0415

        d = dict(src_dict)
        config_version = d.pop("config_version")

        created_at = datetime.datetime.fromisoformat(d.pop("created_at"))

        def _parse_description(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        description = _parse_description(d.pop("description"))

        def _parse_entity_key_column(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        entity_key_column = _parse_entity_key_column(d.pop("entity_key_column"))

        def _parse_event_time_column(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        event_time_column = _parse_event_time_column(d.pop("event_time_column"))

        id = UUID(d.pop("id"))

        input_schema = ModelAssetReadInputSchema.from_dict(d.pop("input_schema"))

        name = d.pop("name")

        output_schema = ModelAssetReadOutputSchema.from_dict(d.pop("output_schema"))

        def _parse_project_branch_id(data: object) -> None | UUID:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                project_branch_id_type_0 = UUID(data)

                return project_branch_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | UUID, data)

        project_branch_id = _parse_project_branch_id(d.pop("project_branch_id"))

        project_id = UUID(d.pop("project_id"))

        release_policy = ModelAssetReadReleasePolicy.from_dict(d.pop("release_policy"))

        def _parse_target_column(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        target_column = _parse_target_column(d.pop("target_column"))

        task_type = d.pop("task_type")

        def _parse_tenant_id(data: object) -> None | UUID:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                tenant_id_type_0 = UUID(data)

                return tenant_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | UUID, data)

        tenant_id = _parse_tenant_id(d.pop("tenant_id"))

        training_spec = ModelAssetReadTrainingSpec.from_dict(d.pop("training_spec"))

        updated_at = datetime.datetime.fromisoformat(d.pop("updated_at"))

        model_asset_read = cls(
            config_version=config_version,
            created_at=created_at,
            description=description,
            entity_key_column=entity_key_column,
            event_time_column=event_time_column,
            id=id,
            input_schema=input_schema,
            name=name,
            output_schema=output_schema,
            project_branch_id=project_branch_id,
            project_id=project_id,
            release_policy=release_policy,
            target_column=target_column,
            task_type=task_type,
            tenant_id=tenant_id,
            training_spec=training_spec,
            updated_at=updated_at,
        )

        model_asset_read.additional_properties = d
        return model_asset_read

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
