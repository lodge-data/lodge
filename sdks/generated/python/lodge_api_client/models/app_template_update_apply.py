from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.app_template_update_apply_definitions import AppTemplateUpdateApplyDefinitions
    from ..models.app_template_update_apply_dependencies import AppTemplateUpdateApplyDependencies
    from ..models.app_template_update_apply_entity_types import AppTemplateUpdateApplyEntityTypes
    from ..models.app_template_update_apply_files import AppTemplateUpdateApplyFiles
    from ..models.app_template_update_apply_relationship_types import AppTemplateUpdateApplyRelationshipTypes


T = TypeVar("T", bound="AppTemplateUpdateApply")


@_attrs_define
class AppTemplateUpdateApply:
    """
    Attributes:
        digest (str): The preview's digest; refused when anything changed since.
        to_version (int): The version the preview was for.
        definitions (AppTemplateUpdateApplyDefinitions | Unset): yours or template for every conflicted definition, by
            its source_id.
        dependencies (AppTemplateUpdateApplyDependencies | Unset): yours or template for every conflicted package.
        entity_types (AppTemplateUpdateApplyEntityTypes | Unset): bind, add or skip for each entity type socket new in
            that version.
        files (AppTemplateUpdateApplyFiles | Unset): An answer for every conflicted file, by path.
        relationship_types (AppTemplateUpdateApplyRelationshipTypes | Unset): bind, add or skip for each relationship
            type socket new in that version.
    """

    digest: str
    to_version: int
    definitions: AppTemplateUpdateApplyDefinitions | Unset = UNSET
    dependencies: AppTemplateUpdateApplyDependencies | Unset = UNSET
    entity_types: AppTemplateUpdateApplyEntityTypes | Unset = UNSET
    files: AppTemplateUpdateApplyFiles | Unset = UNSET
    relationship_types: AppTemplateUpdateApplyRelationshipTypes | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        digest = self.digest

        to_version = self.to_version

        definitions: dict[str, Any] | Unset = UNSET
        if not isinstance(self.definitions, Unset):
            definitions = self.definitions.to_dict()

        dependencies: dict[str, Any] | Unset = UNSET
        if not isinstance(self.dependencies, Unset):
            dependencies = self.dependencies.to_dict()

        entity_types: dict[str, Any] | Unset = UNSET
        if not isinstance(self.entity_types, Unset):
            entity_types = self.entity_types.to_dict()

        files: dict[str, Any] | Unset = UNSET
        if not isinstance(self.files, Unset):
            files = self.files.to_dict()

        relationship_types: dict[str, Any] | Unset = UNSET
        if not isinstance(self.relationship_types, Unset):
            relationship_types = self.relationship_types.to_dict()

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "digest": digest,
                "to_version": to_version,
            }
        )
        if definitions is not UNSET:
            field_dict["definitions"] = definitions
        if dependencies is not UNSET:
            field_dict["dependencies"] = dependencies
        if entity_types is not UNSET:
            field_dict["entity_types"] = entity_types
        if files is not UNSET:
            field_dict["files"] = files
        if relationship_types is not UNSET:
            field_dict["relationship_types"] = relationship_types

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.app_template_update_apply_definitions import AppTemplateUpdateApplyDefinitions  # noqa: PLC0415
        from ..models.app_template_update_apply_dependencies import AppTemplateUpdateApplyDependencies  # noqa: PLC0415
        from ..models.app_template_update_apply_entity_types import AppTemplateUpdateApplyEntityTypes  # noqa: PLC0415
        from ..models.app_template_update_apply_files import AppTemplateUpdateApplyFiles  # noqa: PLC0415
        from ..models.app_template_update_apply_relationship_types import AppTemplateUpdateApplyRelationshipTypes  # noqa: PLC0415

        d = dict(src_dict)
        digest = d.pop("digest")

        to_version = d.pop("to_version")

        _definitions = d.pop("definitions", UNSET)
        definitions: AppTemplateUpdateApplyDefinitions | Unset
        if isinstance(_definitions, Unset):
            definitions = UNSET
        else:
            definitions = AppTemplateUpdateApplyDefinitions.from_dict(_definitions)

        _dependencies = d.pop("dependencies", UNSET)
        dependencies: AppTemplateUpdateApplyDependencies | Unset
        if isinstance(_dependencies, Unset):
            dependencies = UNSET
        else:
            dependencies = AppTemplateUpdateApplyDependencies.from_dict(_dependencies)

        _entity_types = d.pop("entity_types", UNSET)
        entity_types: AppTemplateUpdateApplyEntityTypes | Unset
        if isinstance(_entity_types, Unset):
            entity_types = UNSET
        else:
            entity_types = AppTemplateUpdateApplyEntityTypes.from_dict(_entity_types)

        _files = d.pop("files", UNSET)
        files: AppTemplateUpdateApplyFiles | Unset
        if isinstance(_files, Unset):
            files = UNSET
        else:
            files = AppTemplateUpdateApplyFiles.from_dict(_files)

        _relationship_types = d.pop("relationship_types", UNSET)
        relationship_types: AppTemplateUpdateApplyRelationshipTypes | Unset
        if isinstance(_relationship_types, Unset):
            relationship_types = UNSET
        else:
            relationship_types = AppTemplateUpdateApplyRelationshipTypes.from_dict(_relationship_types)

        app_template_update_apply = cls(
            digest=digest,
            to_version=to_version,
            definitions=definitions,
            dependencies=dependencies,
            entity_types=entity_types,
            files=files,
            relationship_types=relationship_types,
        )

        app_template_update_apply.additional_properties = d
        return app_template_update_apply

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
