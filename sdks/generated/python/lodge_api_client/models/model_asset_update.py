from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.model_asset_update_release_policy_type_0 import ModelAssetUpdateReleasePolicyType0
    from ..models.model_asset_update_training_spec_type_0 import ModelAssetUpdateTrainingSpecType0


T = TypeVar("T", bound="ModelAssetUpdate")


@_attrs_define
class ModelAssetUpdate:
    """
    Attributes:
        description (None | str | Unset):
        expected_config_version (int | None | Unset):
        name (None | str | Unset):
        release_policy (ModelAssetUpdateReleasePolicyType0 | None | Unset):
        training_spec (ModelAssetUpdateTrainingSpecType0 | None | Unset):
    """

    description: None | str | Unset = UNSET
    expected_config_version: int | None | Unset = UNSET
    name: None | str | Unset = UNSET
    release_policy: ModelAssetUpdateReleasePolicyType0 | None | Unset = UNSET
    training_spec: ModelAssetUpdateTrainingSpecType0 | None | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        from ..models.model_asset_update_release_policy_type_0 import ModelAssetUpdateReleasePolicyType0  # noqa: PLC0415
        from ..models.model_asset_update_training_spec_type_0 import ModelAssetUpdateTrainingSpecType0  # noqa: PLC0415

        description: None | str | Unset
        if isinstance(self.description, Unset):
            description = UNSET
        else:
            description = self.description

        expected_config_version: int | None | Unset
        if isinstance(self.expected_config_version, Unset):
            expected_config_version = UNSET
        else:
            expected_config_version = self.expected_config_version

        name: None | str | Unset
        if isinstance(self.name, Unset):
            name = UNSET
        else:
            name = self.name

        release_policy: dict[str, Any] | None | Unset
        if isinstance(self.release_policy, Unset):
            release_policy = UNSET
        elif isinstance(self.release_policy, ModelAssetUpdateReleasePolicyType0):
            release_policy = self.release_policy.to_dict()
        else:
            release_policy = self.release_policy

        training_spec: dict[str, Any] | None | Unset
        if isinstance(self.training_spec, Unset):
            training_spec = UNSET
        elif isinstance(self.training_spec, ModelAssetUpdateTrainingSpecType0):
            training_spec = self.training_spec.to_dict()
        else:
            training_spec = self.training_spec

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update({})
        if description is not UNSET:
            field_dict["description"] = description
        if expected_config_version is not UNSET:
            field_dict["expected_config_version"] = expected_config_version
        if name is not UNSET:
            field_dict["name"] = name
        if release_policy is not UNSET:
            field_dict["release_policy"] = release_policy
        if training_spec is not UNSET:
            field_dict["training_spec"] = training_spec

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.model_asset_update_release_policy_type_0 import ModelAssetUpdateReleasePolicyType0  # noqa: PLC0415
        from ..models.model_asset_update_training_spec_type_0 import ModelAssetUpdateTrainingSpecType0  # noqa: PLC0415

        d = dict(src_dict)

        def _parse_description(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        description = _parse_description(d.pop("description", UNSET))

        def _parse_expected_config_version(data: object) -> int | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(int | None | Unset, data)

        expected_config_version = _parse_expected_config_version(d.pop("expected_config_version", UNSET))

        def _parse_name(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        name = _parse_name(d.pop("name", UNSET))

        def _parse_release_policy(data: object) -> ModelAssetUpdateReleasePolicyType0 | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                release_policy_type_0 = ModelAssetUpdateReleasePolicyType0.from_dict(data)

                return release_policy_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(ModelAssetUpdateReleasePolicyType0 | None | Unset, data)

        release_policy = _parse_release_policy(d.pop("release_policy", UNSET))

        def _parse_training_spec(data: object) -> ModelAssetUpdateTrainingSpecType0 | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                training_spec_type_0 = ModelAssetUpdateTrainingSpecType0.from_dict(data)

                return training_spec_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(ModelAssetUpdateTrainingSpecType0 | None | Unset, data)

        training_spec = _parse_training_spec(d.pop("training_spec", UNSET))

        model_asset_update = cls(
            description=description,
            expected_config_version=expected_config_version,
            name=name,
            release_policy=release_policy,
            training_spec=training_spec,
        )

        model_asset_update.additional_properties = d
        return model_asset_update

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
