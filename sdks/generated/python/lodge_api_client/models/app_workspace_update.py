from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.app_workspace_update_dependencies_type_0 import AppWorkspaceUpdateDependenciesType0
    from ..models.app_workspace_update_files_upsert_type_0 import AppWorkspaceUpdateFilesUpsertType0
    from ..models.app_workspace_update_source_files_type_0 import AppWorkspaceUpdateSourceFilesType0


T = TypeVar("T", bound="AppWorkspaceUpdate")


@_attrs_define
class AppWorkspaceUpdate:
    """Change an app workspace by sending only what changes.

    ``patch`` (a standard unified diff, or the apply_patch envelope) edits
    existing files, ``files_upsert`` creates or rewrites whole files,
    ``directories_upsert`` adds empty directories and ``delete_paths`` removes
    files or directories. They apply in the order deletes, upserts, patch
    against the current tree, so every file you do not name stays
    byte-for-byte. Never resend unchanged files. The update is atomic and
    guarded by ``expected_revision``: 409 names the current revision when it is
    stale, and 422 writes nothing when a patch or path is bad.

    ``source_files`` on its own is another spelling of ``files_upsert``. Only
    with ``replace_source_files: true`` is it a whole-tree replacement, for the
    rare deliberate rewrite; that mode cannot be combined with the changed-files
    fields.

        Attributes:
            delete_paths (list[str] | None | Unset): Files or directories to remove. Each must exist. Applied before
                files_upsert and patch.
            dependencies (AppWorkspaceUpdateDependenciesType0 | None | Unset): npm dependencies (package name to exact
                version), sent on its own or with source_files. Changed-files edits derive dependencies from package.json, so
                change package.json in patch or files_upsert instead.
            description (None | str | Unset): New workspace description.
            directories_upsert (list[str] | None | Unset): Empty directories to create. Files create their parent
                directories.
            expected_revision (int | None | Unset): The revision you last read (the workspace's `revision`). Required when
                source changes. A stale value returns 409 whose detail names the current revision: re-read, reconcile, and
                retry.
            files_upsert (AppWorkspaceUpdateFilesUpsertType0 | None | Unset): Whole contents of only the files to create or
                rewrite, keyed by path. Never resend unchanged files: every file not named here stays byte-for-byte. Prefer
                patch for a small edit to a large file. source_files without replace_source_files is the same upsert.
            name (None | str | Unset): New workspace name.
            patch (None | str | Unset): Changed lines of existing files. Default format: a standard unified diff (`git diff`
                or `diff -u` output; a/ and b/ prefixes optional; `--- /dev/null` adds a file and `+++ /dev/null` deletes one),
                for example:
                --- a/src/App.tsx
                +++ b/src/App.tsx
                @@ -1,2 +1,2 @@
                 import { useState } from 'react';
                -const title = 'Old';
                +const title = 'New';
                Also accepted: the apply_patch envelope, for example:
                *** Begin Patch
                *** Update File: src/App.tsx
                @@
                -const title = 'Old';
                +const title = 'New';
                *** End Patch
                Hunks are located by their context lines, so copy them from the current file; header line numbers only choose
                between identical matches. Applied after delete_paths and files_upsert. A hunk that does not apply returns 422
                and nothing is written.
            replace_source_files (bool | Unset): Makes source_files a whole-tree replacement that deletes every existing
                file it omits. Only for a deliberate rewrite of the whole app; cannot be combined with patch, files_upsert,
                directories_upsert, delete_paths or source_directories. Default: False.
            restore_older_files (bool | Unset): Allows a whole file you send to be an earlier version of itself. Without it,
                a save that puts back an older copy returns 409 naming the files, because it undoes the edits made since. Set it
                only when undoing them is what was asked. Default: False.
            source_directories (list[str] | None | Unset): The complete list of empty directories, sent on its own. With
                changed-files edits use directories_upsert instead.
            source_files (AppWorkspaceUpdateSourceFilesType0 | None | Unset): Without replace_source_files: the same as
                files_upsert, whole contents of only the files to create or rewrite, and every file not named stays byte-for-
                byte (send one of source_files or files_upsert, not both). With replace_source_files: true: the complete new
                source tree, which must include src/main.tsx; every existing file it omits is deleted and listed in
                deleted_paths.
    """

    delete_paths: list[str] | None | Unset = UNSET
    dependencies: AppWorkspaceUpdateDependenciesType0 | None | Unset = UNSET
    description: None | str | Unset = UNSET
    directories_upsert: list[str] | None | Unset = UNSET
    expected_revision: int | None | Unset = UNSET
    files_upsert: AppWorkspaceUpdateFilesUpsertType0 | None | Unset = UNSET
    name: None | str | Unset = UNSET
    patch: None | str | Unset = UNSET
    replace_source_files: bool | Unset = False
    restore_older_files: bool | Unset = False
    source_directories: list[str] | None | Unset = UNSET
    source_files: AppWorkspaceUpdateSourceFilesType0 | None | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        from ..models.app_workspace_update_dependencies_type_0 import AppWorkspaceUpdateDependenciesType0  # noqa: PLC0415
        from ..models.app_workspace_update_files_upsert_type_0 import AppWorkspaceUpdateFilesUpsertType0  # noqa: PLC0415
        from ..models.app_workspace_update_source_files_type_0 import AppWorkspaceUpdateSourceFilesType0  # noqa: PLC0415

        delete_paths: list[str] | None | Unset
        if isinstance(self.delete_paths, Unset):
            delete_paths = UNSET
        elif isinstance(self.delete_paths, list):
            delete_paths = self.delete_paths

        else:
            delete_paths = self.delete_paths

        dependencies: dict[str, Any] | None | Unset
        if isinstance(self.dependencies, Unset):
            dependencies = UNSET
        elif isinstance(self.dependencies, AppWorkspaceUpdateDependenciesType0):
            dependencies = self.dependencies.to_dict()
        else:
            dependencies = self.dependencies

        description: None | str | Unset
        if isinstance(self.description, Unset):
            description = UNSET
        else:
            description = self.description

        directories_upsert: list[str] | None | Unset
        if isinstance(self.directories_upsert, Unset):
            directories_upsert = UNSET
        elif isinstance(self.directories_upsert, list):
            directories_upsert = self.directories_upsert

        else:
            directories_upsert = self.directories_upsert

        expected_revision: int | None | Unset
        if isinstance(self.expected_revision, Unset):
            expected_revision = UNSET
        else:
            expected_revision = self.expected_revision

        files_upsert: dict[str, Any] | None | Unset
        if isinstance(self.files_upsert, Unset):
            files_upsert = UNSET
        elif isinstance(self.files_upsert, AppWorkspaceUpdateFilesUpsertType0):
            files_upsert = self.files_upsert.to_dict()
        else:
            files_upsert = self.files_upsert

        name: None | str | Unset
        if isinstance(self.name, Unset):
            name = UNSET
        else:
            name = self.name

        patch: None | str | Unset
        if isinstance(self.patch, Unset):
            patch = UNSET
        else:
            patch = self.patch

        replace_source_files = self.replace_source_files

        restore_older_files = self.restore_older_files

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
        elif isinstance(self.source_files, AppWorkspaceUpdateSourceFilesType0):
            source_files = self.source_files.to_dict()
        else:
            source_files = self.source_files

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update({})
        if delete_paths is not UNSET:
            field_dict["delete_paths"] = delete_paths
        if dependencies is not UNSET:
            field_dict["dependencies"] = dependencies
        if description is not UNSET:
            field_dict["description"] = description
        if directories_upsert is not UNSET:
            field_dict["directories_upsert"] = directories_upsert
        if expected_revision is not UNSET:
            field_dict["expected_revision"] = expected_revision
        if files_upsert is not UNSET:
            field_dict["files_upsert"] = files_upsert
        if name is not UNSET:
            field_dict["name"] = name
        if patch is not UNSET:
            field_dict["patch"] = patch
        if replace_source_files is not UNSET:
            field_dict["replace_source_files"] = replace_source_files
        if restore_older_files is not UNSET:
            field_dict["restore_older_files"] = restore_older_files
        if source_directories is not UNSET:
            field_dict["source_directories"] = source_directories
        if source_files is not UNSET:
            field_dict["source_files"] = source_files

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.app_workspace_update_dependencies_type_0 import AppWorkspaceUpdateDependenciesType0  # noqa: PLC0415
        from ..models.app_workspace_update_files_upsert_type_0 import AppWorkspaceUpdateFilesUpsertType0  # noqa: PLC0415
        from ..models.app_workspace_update_source_files_type_0 import AppWorkspaceUpdateSourceFilesType0  # noqa: PLC0415

        d = dict(src_dict)

        def _parse_delete_paths(data: object) -> list[str] | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, list):
                    raise TypeError()
                delete_paths_type_0 = cast(list[str], data)

                return delete_paths_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(list[str] | None | Unset, data)

        delete_paths = _parse_delete_paths(d.pop("delete_paths", UNSET))

        def _parse_dependencies(data: object) -> AppWorkspaceUpdateDependenciesType0 | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                dependencies_type_0 = AppWorkspaceUpdateDependenciesType0.from_dict(data)

                return dependencies_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(AppWorkspaceUpdateDependenciesType0 | None | Unset, data)

        dependencies = _parse_dependencies(d.pop("dependencies", UNSET))

        def _parse_description(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        description = _parse_description(d.pop("description", UNSET))

        def _parse_directories_upsert(data: object) -> list[str] | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, list):
                    raise TypeError()
                directories_upsert_type_0 = cast(list[str], data)

                return directories_upsert_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(list[str] | None | Unset, data)

        directories_upsert = _parse_directories_upsert(d.pop("directories_upsert", UNSET))

        def _parse_expected_revision(data: object) -> int | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(int | None | Unset, data)

        expected_revision = _parse_expected_revision(d.pop("expected_revision", UNSET))

        def _parse_files_upsert(data: object) -> AppWorkspaceUpdateFilesUpsertType0 | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                files_upsert_type_0 = AppWorkspaceUpdateFilesUpsertType0.from_dict(data)

                return files_upsert_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(AppWorkspaceUpdateFilesUpsertType0 | None | Unset, data)

        files_upsert = _parse_files_upsert(d.pop("files_upsert", UNSET))

        def _parse_name(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        name = _parse_name(d.pop("name", UNSET))

        def _parse_patch(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        patch = _parse_patch(d.pop("patch", UNSET))

        replace_source_files = d.pop("replace_source_files", UNSET)

        restore_older_files = d.pop("restore_older_files", UNSET)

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

        def _parse_source_files(data: object) -> AppWorkspaceUpdateSourceFilesType0 | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                source_files_type_0 = AppWorkspaceUpdateSourceFilesType0.from_dict(data)

                return source_files_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(AppWorkspaceUpdateSourceFilesType0 | None | Unset, data)

        source_files = _parse_source_files(d.pop("source_files", UNSET))

        app_workspace_update = cls(
            delete_paths=delete_paths,
            dependencies=dependencies,
            description=description,
            directories_upsert=directories_upsert,
            expected_revision=expected_revision,
            files_upsert=files_upsert,
            name=name,
            patch=patch,
            replace_source_files=replace_source_files,
            restore_older_files=restore_older_files,
            source_directories=source_directories,
            source_files=source_files,
        )

        app_workspace_update.additional_properties = d
        return app_workspace_update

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
