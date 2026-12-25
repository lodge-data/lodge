from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..models.model_asset_create_task_type import ModelAssetCreateTaskType
from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.model_asset_create_release_policy import ModelAssetCreateReleasePolicy
    from ..models.model_asset_create_training_spec import ModelAssetCreateTrainingSpec


T = TypeVar("T", bound="ModelAssetCreate")


@_attrs_define
class ModelAssetCreate:
    """
    Attributes:
        name (str):
        task_type (ModelAssetCreateTaskType):
        description (None | str | Unset):
        entity_key_column (None | str | Unset):
        event_time_column (None | str | Unset):
        release_policy (ModelAssetCreateReleasePolicy | Unset):
        target_column (None | str | Unset):
        training_spec (ModelAssetCreateTrainingSpec | Unset):
        training_table_id (None | Unset | UUID):
        training_transaction_id (None | Unset | UUID):
    """

    name: str
    task_type: ModelAssetCreateTaskType
    description: None | str | Unset = UNSET
    entity_key_column: None | str | Unset = UNSET
    event_time_column: None | str | Unset = UNSET
    release_policy: ModelAssetCreateReleasePolicy | Unset = UNSET
    target_column: None | str | Unset = UNSET
    training_spec: ModelAssetCreateTrainingSpec | Unset = UNSET
    training_table_id: None | Unset | UUID = UNSET
    training_transaction_id: None | Unset | UUID = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        name = self.name

        task_type = self.task_type.value

        description: None | str | Unset
        if isinstance(self.description, Unset):
            description = UNSET
        else:
            description = self.description

        entity_key_column: None | str | Unset
        if isinstance(self.entity_key_column, Unset):
            entity_key_column = UNSET
        else:
            entity_key_column = self.entity_key_column

        event_time_column: None | str | Unset
        if isinstance(self.event_time_column, Unset):
            event_time_column = UNSET
        else:
            event_time_column = self.event_time_column

        release_policy: dict[str, Any] | Unset = UNSET
        if not isinstance(self.release_policy, Unset):
            release_policy = self.release_policy.to_dict()

        target_column: None | str | Unset
        if isinstance(self.target_column, Unset):
            target_column = UNSET
        else:
            target_column = self.target_column

        training_spec: dict[str, Any] | Unset = UNSET
        if not isinstance(self.training_spec, Unset):
            training_spec = self.training_spec.to_dict()

        training_table_id: None | str | Unset
        if isinstance(self.training_table_id, Unset):
            training_table_id = UNSET
        elif isinstance(self.training_table_id, UUID):
            training_table_id = str(self.training_table_id)
        else:
            training_table_id = self.training_table_id

        training_transaction_id: None | str | Unset
        if isinstance(self.training_transaction_id, Unset):
            training_transaction_id = UNSET
        elif isinstance(self.training_transaction_id, UUID):
            training_transaction_id = str(self.training_transaction_id)
        else:
            training_transaction_id = self.training_transaction_id

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "name": name,
                "task_type": task_type,
            }
        )
        if description is not UNSET:
            field_dict["description"] = description
        if entity_key_column is not UNSET:
            field_dict["entity_key_column"] = entity_key_column
        if event_time_column is not UNSET:
            field_dict["event_time_column"] = event_time_column
        if release_policy is not UNSET:
            field_dict["release_policy"] = release_policy
        if target_column is not UNSET:
            field_dict["target_column"] = target_column
        if training_spec is not UNSET:
            field_dict["training_spec"] = training_spec
        if training_table_id is not UNSET:
            field_dict["training_table_id"] = training_table_id
        if training_transaction_id is not UNSET:
            field_dict["training_transaction_id"] = training_transaction_id

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.model_asset_create_release_policy import ModelAssetCreateReleasePolicy  # noqa: PLC0415
        from ..models.model_asset_create_training_spec import ModelAssetCreateTrainingSpec  # noqa: PLC0415

        d = dict(src_dict)
        name = d.pop("name")

        task_type = ModelAssetCreateTaskType(d.pop("task_type"))

        def _parse_description(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        description = _parse_description(d.pop("description", UNSET))

        def _parse_entity_key_column(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        entity_key_column = _parse_entity_key_column(d.pop("entity_key_column", UNSET))

        def _parse_event_time_column(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        event_time_column = _parse_event_time_column(d.pop("event_time_column", UNSET))

        _release_policy = d.pop("release_policy", UNSET)
        release_policy: ModelAssetCreateReleasePolicy | Unset
        if isinstance(_release_policy, Unset):
            release_policy = UNSET
        else:
            release_policy = ModelAssetCreateReleasePolicy.from_dict(_release_policy)

        def _parse_target_column(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        target_column = _parse_target_column(d.pop("target_column", UNSET))

        _training_spec = d.pop("training_spec", UNSET)
        training_spec: ModelAssetCreateTrainingSpec | Unset
        if isinstance(_training_spec, Unset):
            training_spec = UNSET
        else:
            training_spec = ModelAssetCreateTrainingSpec.from_dict(_training_spec)

        def _parse_training_table_id(data: object) -> None | Unset | UUID:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                training_table_id_type_0 = UUID(data)

                return training_table_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | UUID, data)

        training_table_id = _parse_training_table_id(d.pop("training_table_id", UNSET))

        def _parse_training_transaction_id(data: object) -> None | Unset | UUID:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                training_transaction_id_type_0 = UUID(data)

                return training_transaction_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | UUID, data)

        training_transaction_id = _parse_training_transaction_id(d.pop("training_transaction_id", UNSET))

        model_asset_create = cls(
            name=name,
            task_type=task_type,
            description=description,
            entity_key_column=entity_key_column,
            event_time_column=event_time_column,
            release_policy=release_policy,
            target_column=target_column,
            training_spec=training_spec,
            training_table_id=training_table_id,
            training_transaction_id=training_transaction_id,
        )

        model_asset_create.additional_properties = d
        return model_asset_create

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
