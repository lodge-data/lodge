from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

if TYPE_CHECKING:
    from ..models.definition_change_item import DefinitionChangeItem
    from ..models.dependency_change_item import DependencyChangeItem
    from ..models.file_change_item import FileChangeItem
    from ..models.new_sockets import NewSockets
    from ..models.type_change_item import TypeChangeItem


T = TypeVar("T", bound="AppTemplateUpdatePreview")


@_attrs_define
class AppTemplateUpdatePreview:
    """
    Attributes:
        app_name (str):
        app_revision (int):
        app_workspace_id (UUID):
        conflicts (int):
        definitions (list[DefinitionChangeItem]):
        dependencies (list[DependencyChangeItem]):
        digest (str):
        files (list[FileChangeItem]): Every file the update changes.
        from_version (int):
        install_id (UUID):
        new_sockets (NewSockets):
        source_directories (list[str]):
        template_id (UUID):
        template_name (str):
        to_version (int):
        type_changes (list[TypeChangeItem]):
        unanswered (list[str]): New sockets still without an answer.
    """

    app_name: str
    app_revision: int
    app_workspace_id: UUID
    conflicts: int
    definitions: list[DefinitionChangeItem]
    dependencies: list[DependencyChangeItem]
    digest: str
    files: list[FileChangeItem]
    from_version: int
    install_id: UUID
    new_sockets: NewSockets
    source_directories: list[str]
    template_id: UUID
    template_name: str
    to_version: int
    type_changes: list[TypeChangeItem]
    unanswered: list[str]
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        app_name = self.app_name

        app_revision = self.app_revision

        app_workspace_id = str(self.app_workspace_id)

        conflicts = self.conflicts

        definitions = []
        for definitions_item_data in self.definitions:
            definitions_item = definitions_item_data.to_dict()
            definitions.append(definitions_item)

        dependencies = []
        for dependencies_item_data in self.dependencies:
            dependencies_item = dependencies_item_data.to_dict()
            dependencies.append(dependencies_item)

        digest = self.digest

        files = []
        for files_item_data in self.files:
            files_item = files_item_data.to_dict()
            files.append(files_item)

        from_version = self.from_version

        install_id = str(self.install_id)

        new_sockets = self.new_sockets.to_dict()

        source_directories = self.source_directories

        template_id = str(self.template_id)

        template_name = self.template_name

        to_version = self.to_version

        type_changes = []
        for type_changes_item_data in self.type_changes:
            type_changes_item = type_changes_item_data.to_dict()
            type_changes.append(type_changes_item)

        unanswered = self.unanswered

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "app_name": app_name,
                "app_revision": app_revision,
                "app_workspace_id": app_workspace_id,
                "conflicts": conflicts,
                "definitions": definitions,
                "dependencies": dependencies,
                "digest": digest,
                "files": files,
                "from_version": from_version,
                "install_id": install_id,
                "new_sockets": new_sockets,
                "source_directories": source_directories,
                "template_id": template_id,
                "template_name": template_name,
                "to_version": to_version,
                "type_changes": type_changes,
                "unanswered": unanswered,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.definition_change_item import DefinitionChangeItem  # noqa: PLC0415
        from ..models.dependency_change_item import DependencyChangeItem  # noqa: PLC0415
        from ..models.file_change_item import FileChangeItem  # noqa: PLC0415
        from ..models.new_sockets import NewSockets  # noqa: PLC0415
        from ..models.type_change_item import TypeChangeItem  # noqa: PLC0415

        d = dict(src_dict)
        app_name = d.pop("app_name")

        app_revision = d.pop("app_revision")

        app_workspace_id = UUID(d.pop("app_workspace_id"))

        conflicts = d.pop("conflicts")

        definitions = []
        _definitions = d.pop("definitions")
        for definitions_item_data in _definitions:
            definitions_item = DefinitionChangeItem.from_dict(definitions_item_data)

            definitions.append(definitions_item)

        dependencies = []
        _dependencies = d.pop("dependencies")
        for dependencies_item_data in _dependencies:
            dependencies_item = DependencyChangeItem.from_dict(dependencies_item_data)

            dependencies.append(dependencies_item)

        digest = d.pop("digest")

        files = []
        _files = d.pop("files")
        for files_item_data in _files:
            files_item = FileChangeItem.from_dict(files_item_data)

            files.append(files_item)

        from_version = d.pop("from_version")

        install_id = UUID(d.pop("install_id"))

        new_sockets = NewSockets.from_dict(d.pop("new_sockets"))

        source_directories = cast(list[str], d.pop("source_directories"))

        template_id = UUID(d.pop("template_id"))

        template_name = d.pop("template_name")

        to_version = d.pop("to_version")

        type_changes = []
        _type_changes = d.pop("type_changes")
        for type_changes_item_data in _type_changes:
            type_changes_item = TypeChangeItem.from_dict(type_changes_item_data)

            type_changes.append(type_changes_item)

        unanswered = cast(list[str], d.pop("unanswered"))

        app_template_update_preview = cls(
            app_name=app_name,
            app_revision=app_revision,
            app_workspace_id=app_workspace_id,
            conflicts=conflicts,
            definitions=definitions,
            dependencies=dependencies,
            digest=digest,
            files=files,
            from_version=from_version,
            install_id=install_id,
            new_sockets=new_sockets,
            source_directories=source_directories,
            template_id=template_id,
            template_name=template_name,
            to_version=to_version,
            type_changes=type_changes,
            unanswered=unanswered,
        )

        app_template_update_preview.additional_properties = d
        return app_template_update_preview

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
