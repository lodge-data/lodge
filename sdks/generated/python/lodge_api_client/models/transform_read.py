from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.transform_read_inputs_item import TransformReadInputsItem
    from ..models.transform_read_operation_config import TransformReadOperationConfig


T = TypeVar("T", bound="TransformRead")


@_attrs_define
class TransformRead:
    """
    Attributes:
        archived_at (datetime.datetime | None):
        created_at (datetime.datetime):
        created_by (None | UUID):
        description (None | str):
        display_name (str):
        id (UUID):
        inputs (list[TransformReadInputsItem]):
        kind (str):
        output_asset_id (None | UUID):
        output_asset_kind (None | str):
        project_id (UUID):
        source_code (str):
        updated_at (datetime.datetime):
        version (int):
        warnings (list[str]): Problems that do not stop the transform from saving or running. Python code that never
            returns `__lodge_row_sources` is listed here: its values cannot be traced to the rows they came from. Fix the
            code with `update_transform`.
        auto_rerun_on_upstream (bool | Unset):  Default: False.
        last_run_at (datetime.datetime | None | Unset):
        operation_config (TransformReadOperationConfig | Unset):
        operation_kind (str | Unset):  Default: 'code'.
        project_branch_id (None | Unset | UUID):
        published_at (datetime.datetime | None | Unset):
        published_by (None | Unset | UUID):
        published_version_id (None | Unset | UUID):
        schedule_cron (None | str | Unset):
    """

    archived_at: datetime.datetime | None
    created_at: datetime.datetime
    created_by: None | UUID
    description: None | str
    display_name: str
    id: UUID
    inputs: list[TransformReadInputsItem]
    kind: str
    output_asset_id: None | UUID
    output_asset_kind: None | str
    project_id: UUID
    source_code: str
    updated_at: datetime.datetime
    version: int
    warnings: list[str]
    auto_rerun_on_upstream: bool | Unset = False
    last_run_at: datetime.datetime | None | Unset = UNSET
    operation_config: TransformReadOperationConfig | Unset = UNSET
    operation_kind: str | Unset = "code"
    project_branch_id: None | Unset | UUID = UNSET
    published_at: datetime.datetime | None | Unset = UNSET
    published_by: None | Unset | UUID = UNSET
    published_version_id: None | Unset | UUID = UNSET
    schedule_cron: None | str | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        archived_at: None | str
        if isinstance(self.archived_at, datetime.datetime):
            archived_at = self.archived_at.isoformat()
        else:
            archived_at = self.archived_at

        created_at = self.created_at.isoformat()

        created_by: None | str
        if isinstance(self.created_by, UUID):
            created_by = str(self.created_by)
        else:
            created_by = self.created_by

        description: None | str
        description = self.description

        display_name = self.display_name

        id = str(self.id)

        inputs = []
        for inputs_item_data in self.inputs:
            inputs_item = inputs_item_data.to_dict()
            inputs.append(inputs_item)

        kind = self.kind

        output_asset_id: None | str
        if isinstance(self.output_asset_id, UUID):
            output_asset_id = str(self.output_asset_id)
        else:
            output_asset_id = self.output_asset_id

        output_asset_kind: None | str
        output_asset_kind = self.output_asset_kind

        project_id = str(self.project_id)

        source_code = self.source_code

        updated_at = self.updated_at.isoformat()

        version = self.version

        warnings = self.warnings

        auto_rerun_on_upstream = self.auto_rerun_on_upstream

        last_run_at: None | str | Unset
        if isinstance(self.last_run_at, Unset):
            last_run_at = UNSET
        elif isinstance(self.last_run_at, datetime.datetime):
            last_run_at = self.last_run_at.isoformat()
        else:
            last_run_at = self.last_run_at

        operation_config: dict[str, Any] | Unset = UNSET
        if not isinstance(self.operation_config, Unset):
            operation_config = self.operation_config.to_dict()

        operation_kind = self.operation_kind

        project_branch_id: None | str | Unset
        if isinstance(self.project_branch_id, Unset):
            project_branch_id = UNSET
        elif isinstance(self.project_branch_id, UUID):
            project_branch_id = str(self.project_branch_id)
        else:
            project_branch_id = self.project_branch_id

        published_at: None | str | Unset
        if isinstance(self.published_at, Unset):
            published_at = UNSET
        elif isinstance(self.published_at, datetime.datetime):
            published_at = self.published_at.isoformat()
        else:
            published_at = self.published_at

        published_by: None | str | Unset
        if isinstance(self.published_by, Unset):
            published_by = UNSET
        elif isinstance(self.published_by, UUID):
            published_by = str(self.published_by)
        else:
            published_by = self.published_by

        published_version_id: None | str | Unset
        if isinstance(self.published_version_id, Unset):
            published_version_id = UNSET
        elif isinstance(self.published_version_id, UUID):
            published_version_id = str(self.published_version_id)
        else:
            published_version_id = self.published_version_id

        schedule_cron: None | str | Unset
        if isinstance(self.schedule_cron, Unset):
            schedule_cron = UNSET
        else:
            schedule_cron = self.schedule_cron

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "archived_at": archived_at,
                "created_at": created_at,
                "created_by": created_by,
                "description": description,
                "display_name": display_name,
                "id": id,
                "inputs": inputs,
                "kind": kind,
                "output_asset_id": output_asset_id,
                "output_asset_kind": output_asset_kind,
                "project_id": project_id,
                "source_code": source_code,
                "updated_at": updated_at,
                "version": version,
                "warnings": warnings,
            }
        )
        if auto_rerun_on_upstream is not UNSET:
            field_dict["auto_rerun_on_upstream"] = auto_rerun_on_upstream
        if last_run_at is not UNSET:
            field_dict["last_run_at"] = last_run_at
        if operation_config is not UNSET:
            field_dict["operation_config"] = operation_config
        if operation_kind is not UNSET:
            field_dict["operation_kind"] = operation_kind
        if project_branch_id is not UNSET:
            field_dict["project_branch_id"] = project_branch_id
        if published_at is not UNSET:
            field_dict["published_at"] = published_at
        if published_by is not UNSET:
            field_dict["published_by"] = published_by
        if published_version_id is not UNSET:
            field_dict["published_version_id"] = published_version_id
        if schedule_cron is not UNSET:
            field_dict["schedule_cron"] = schedule_cron

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.transform_read_inputs_item import TransformReadInputsItem  # noqa: PLC0415
        from ..models.transform_read_operation_config import TransformReadOperationConfig  # noqa: PLC0415

        d = dict(src_dict)

        def _parse_archived_at(data: object) -> datetime.datetime | None:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                archived_at_type_0 = datetime.datetime.fromisoformat(data)

                return archived_at_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None, data)

        archived_at = _parse_archived_at(d.pop("archived_at"))

        created_at = datetime.datetime.fromisoformat(d.pop("created_at"))

        def _parse_created_by(data: object) -> None | UUID:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                created_by_type_0 = UUID(data)

                return created_by_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | UUID, data)

        created_by = _parse_created_by(d.pop("created_by"))

        def _parse_description(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        description = _parse_description(d.pop("description"))

        display_name = d.pop("display_name")

        id = UUID(d.pop("id"))

        inputs = []
        _inputs = d.pop("inputs")
        for inputs_item_data in _inputs:
            inputs_item = TransformReadInputsItem.from_dict(inputs_item_data)

            inputs.append(inputs_item)

        kind = d.pop("kind")

        def _parse_output_asset_id(data: object) -> None | UUID:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                output_asset_id_type_0 = UUID(data)

                return output_asset_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | UUID, data)

        output_asset_id = _parse_output_asset_id(d.pop("output_asset_id"))

        def _parse_output_asset_kind(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        output_asset_kind = _parse_output_asset_kind(d.pop("output_asset_kind"))

        project_id = UUID(d.pop("project_id"))

        source_code = d.pop("source_code")

        updated_at = datetime.datetime.fromisoformat(d.pop("updated_at"))

        version = d.pop("version")

        warnings = cast(list[str], d.pop("warnings"))

        auto_rerun_on_upstream = d.pop("auto_rerun_on_upstream", UNSET)

        def _parse_last_run_at(data: object) -> datetime.datetime | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                last_run_at_type_0 = datetime.datetime.fromisoformat(data)

                return last_run_at_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None | Unset, data)

        last_run_at = _parse_last_run_at(d.pop("last_run_at", UNSET))

        _operation_config = d.pop("operation_config", UNSET)
        operation_config: TransformReadOperationConfig | Unset
        if isinstance(_operation_config, Unset):
            operation_config = UNSET
        else:
            operation_config = TransformReadOperationConfig.from_dict(_operation_config)

        operation_kind = d.pop("operation_kind", UNSET)

        def _parse_project_branch_id(data: object) -> None | Unset | UUID:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                project_branch_id_type_0 = UUID(data)

                return project_branch_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | UUID, data)

        project_branch_id = _parse_project_branch_id(d.pop("project_branch_id", UNSET))

        def _parse_published_at(data: object) -> datetime.datetime | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                published_at_type_0 = datetime.datetime.fromisoformat(data)

                return published_at_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None | Unset, data)

        published_at = _parse_published_at(d.pop("published_at", UNSET))

        def _parse_published_by(data: object) -> None | Unset | UUID:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                published_by_type_0 = UUID(data)

                return published_by_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | UUID, data)

        published_by = _parse_published_by(d.pop("published_by", UNSET))

        def _parse_published_version_id(data: object) -> None | Unset | UUID:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                published_version_id_type_0 = UUID(data)

                return published_version_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | UUID, data)

        published_version_id = _parse_published_version_id(d.pop("published_version_id", UNSET))

        def _parse_schedule_cron(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        schedule_cron = _parse_schedule_cron(d.pop("schedule_cron", UNSET))

        transform_read = cls(
            archived_at=archived_at,
            created_at=created_at,
            created_by=created_by,
            description=description,
            display_name=display_name,
            id=id,
            inputs=inputs,
            kind=kind,
            output_asset_id=output_asset_id,
            output_asset_kind=output_asset_kind,
            project_id=project_id,
            source_code=source_code,
            updated_at=updated_at,
            version=version,
            warnings=warnings,
            auto_rerun_on_upstream=auto_rerun_on_upstream,
            last_run_at=last_run_at,
            operation_config=operation_config,
            operation_kind=operation_kind,
            project_branch_id=project_branch_id,
            published_at=published_at,
            published_by=published_by,
            published_version_id=published_version_id,
            schedule_cron=schedule_cron,
        )

        transform_read.additional_properties = d
        return transform_read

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
