from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.app_workspace_create_dependencies_type_0 import AppWorkspaceCreateDependenciesType0
    from ..models.app_workspace_create_source_files_type_0 import AppWorkspaceCreateSourceFilesType0


T = TypeVar("T", bound="AppWorkspaceCreate")


@_attrs_define
class AppWorkspaceCreate:
    """
    Attributes:
        name (str):
        project_id (UUID):
        dependencies (AppWorkspaceCreateDependenciesType0 | None | Unset):
        description (None | str | Unset):
        source_directories (list[str] | None | Unset):
        source_files (AppWorkspaceCreateSourceFilesType0 | None | Unset):
    """

    name: str
    project_id: UUID
    dependencies: AppWorkspaceCreateDependenciesType0 | None | Unset = UNSET
    description: None | str | Unset = UNSET
    source_directories: list[str] | None | Unset = UNSET
    source_files: AppWorkspaceCreateSourceFilesType0 | None | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        from ..models.app_workspace_create_dependencies_type_0 import AppWorkspaceCreateDependenciesType0  # noqa: PLC0415
        from ..models.app_workspace_create_source_files_type_0 import AppWorkspaceCreateSourceFilesType0  # noqa: PLC0415

        name = self.name

        project_id = str(self.project_id)

        dependencies: dict[str, Any] | None | Unset
        if isinstance(self.dependencies, Unset):
            dependencies = UNSET
        elif isinstance(self.dependencies, AppWorkspaceCreateDependenciesType0):
            dependencies = self.dependencies.to_dict()
        else:
            dependencies = self.dependencies

        description: None | str | Unset
        if isinstance(self.description, Unset):
            description = UNSET
        else:
            description = self.description

        source_directories: list[str] | None | Unset
        if isinstance(self.source_directories, Unset):
            source_directories = UNSET
        elif isinstance(self.source_directories, list):
            source_directories = self.source_directories

        else:
            source_directories = self.source_directories

        source_files: dict[str, Any] | None | Unset
        if isinstance(self.source_files, Unset):
            source_files = UNSET
        elif isinstance(self.source_files, AppWorkspaceCreateSourceFilesType0):
            source_files = self.source_files.to_dict()
        else:
            source_files = self.source_files

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "name": name,
                "project_id": project_id,
            }
        )
        if dependencies is not UNSET:
            field_dict["dependencies"] = dependencies
        if description is not UNSET:
            field_dict["description"] = description
        if source_directories is not UNSET:
            field_dict["source_directories"] = source_directories
        if source_files is not UNSET:
            field_dict["source_files"] = source_files

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.app_workspace_create_dependencies_type_0 import AppWorkspaceCreateDependenciesType0  # noqa: PLC0415
        from ..models.app_workspace_create_source_files_type_0 import AppWorkspaceCreateSourceFilesType0  # noqa: PLC0415

        d = dict(src_dict)
        name = d.pop("name")

        project_id = UUID(d.pop("project_id"))

        def _parse_dependencies(data: object) -> AppWorkspaceCreateDependenciesType0 | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                dependencies_type_0 = AppWorkspaceCreateDependenciesType0.from_dict(data)

                return dependencies_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(AppWorkspaceCreateDependenciesType0 | None | Unset, data)

        dependencies = _parse_dependencies(d.pop("dependencies", UNSET))

        def _parse_description(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        description = _parse_description(d.pop("description", UNSET))

        def _parse_source_directories(data: object) -> list[str] | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, list):
                    raise TypeError()
                source_directories_type_0 = cast(list[str], data)

                return source_directories_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(list[str] | None | Unset, data)

        source_directories = _parse_source_directories(d.pop("source_directories", UNSET))

        def _parse_source_files(data: object) -> AppWorkspaceCreateSourceFilesType0 | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                source_files_type_0 = AppWorkspaceCreateSourceFilesType0.from_dict(data)

                return source_files_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(AppWorkspaceCreateSourceFilesType0 | None | Unset, data)

        source_files = _parse_source_files(d.pop("source_files", UNSET))

        app_workspace_create = cls(
            name=name,
            project_id=project_id,
            dependencies=dependencies,
            description=description,
            source_directories=source_directories,
            source_files=source_files,
        )

        app_workspace_create.additional_properties = d
        return app_workspace_create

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
