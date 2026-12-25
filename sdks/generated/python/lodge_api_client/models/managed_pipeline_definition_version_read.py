from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

if TYPE_CHECKING:
    from ..models.managed_pipeline_definition_version_read_snapshot import ManagedPipelineDefinitionVersionReadSnapshot


T = TypeVar("T", bound="ManagedPipelineDefinitionVersionRead")


@_attrs_define
class ManagedPipelineDefinitionVersionRead:
    """
    Attributes:
        change_reason (str):
        created_at (datetime.datetime):
        created_by (None | UUID):
        definition_id (UUID):
        graph_fingerprint (str):
        id (UUID):
        project_id (UUID):
        snapshot (ManagedPipelineDefinitionVersionReadSnapshot):
        updated_at (datetime.datetime):
        version (int):
    """

    change_reason: str
    created_at: datetime.datetime
    created_by: None | UUID
    definition_id: UUID
    graph_fingerprint: str
    id: UUID
    project_id: UUID
    snapshot: ManagedPipelineDefinitionVersionReadSnapshot
    updated_at: datetime.datetime
    version: int
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        change_reason = self.change_reason

        created_at = self.created_at.isoformat()

        created_by: None | str
        if isinstance(self.created_by, UUID):
            created_by = str(self.created_by)
        else:
            created_by = self.created_by

        definition_id = str(self.definition_id)

        graph_fingerprint = self.graph_fingerprint

        id = str(self.id)

        project_id = str(self.project_id)

        snapshot = self.snapshot.to_dict()

        updated_at = self.updated_at.isoformat()

        version = self.version

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "change_reason": change_reason,
                "created_at": created_at,
                "created_by": created_by,
                "definition_id": definition_id,
                "graph_fingerprint": graph_fingerprint,
                "id": id,
                "project_id": project_id,
                "snapshot": snapshot,
                "updated_at": updated_at,
                "version": version,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.managed_pipeline_definition_version_read_snapshot import (
            ManagedPipelineDefinitionVersionReadSnapshot,  # noqa: PLC0415
        )

        d = dict(src_dict)
        change_reason = d.pop("change_reason")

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

        definition_id = UUID(d.pop("definition_id"))

        graph_fingerprint = d.pop("graph_fingerprint")

        id = UUID(d.pop("id"))

        project_id = UUID(d.pop("project_id"))

        snapshot = ManagedPipelineDefinitionVersionReadSnapshot.from_dict(d.pop("snapshot"))

        updated_at = datetime.datetime.fromisoformat(d.pop("updated_at"))

        version = d.pop("version")

        managed_pipeline_definition_version_read = cls(
            change_reason=change_reason,
            created_at=created_at,
            created_by=created_by,
            definition_id=definition_id,
            graph_fingerprint=graph_fingerprint,
            id=id,
            project_id=project_id,
            snapshot=snapshot,
            updated_at=updated_at,
            version=version,
        )

        managed_pipeline_definition_version_read.additional_properties = d
        return managed_pipeline_definition_version_read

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
