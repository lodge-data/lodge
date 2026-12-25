from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

T = TypeVar("T", bound="ModelReleaseRead")


@_attrs_define
class ModelReleaseRead:
    """
    Attributes:
        channel (str):
        created_at (datetime.datetime):
        id (UUID):
        model_id (UUID):
        model_version_id (UUID):
        project_id (UUID):
        released_at (datetime.datetime):
        released_by (UUID):
        superseded_at (datetime.datetime | None):
    """

    channel: str
    created_at: datetime.datetime
    id: UUID
    model_id: UUID
    model_version_id: UUID
    project_id: UUID
    released_at: datetime.datetime
    released_by: UUID
    superseded_at: datetime.datetime | None
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        channel = self.channel

        created_at = self.created_at.isoformat()

        id = str(self.id)

        model_id = str(self.model_id)

        model_version_id = str(self.model_version_id)

        project_id = str(self.project_id)

        released_at = self.released_at.isoformat()

        released_by = str(self.released_by)

        superseded_at: None | str
        if isinstance(self.superseded_at, datetime.datetime):
            superseded_at = self.superseded_at.isoformat()
        else:
            superseded_at = self.superseded_at

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "channel": channel,
                "created_at": created_at,
                "id": id,
                "model_id": model_id,
                "model_version_id": model_version_id,
                "project_id": project_id,
                "released_at": released_at,
                "released_by": released_by,
                "superseded_at": superseded_at,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        channel = d.pop("channel")

        created_at = datetime.datetime.fromisoformat(d.pop("created_at"))

        id = UUID(d.pop("id"))

        model_id = UUID(d.pop("model_id"))

        model_version_id = UUID(d.pop("model_version_id"))

        project_id = UUID(d.pop("project_id"))

        released_at = datetime.datetime.fromisoformat(d.pop("released_at"))

        released_by = UUID(d.pop("released_by"))

        def _parse_superseded_at(data: object) -> datetime.datetime | None:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                superseded_at_type_0 = datetime.datetime.fromisoformat(data)

                return superseded_at_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None, data)

        superseded_at = _parse_superseded_at(d.pop("superseded_at"))

        model_release_read = cls(
            channel=channel,
            created_at=created_at,
            id=id,
            model_id=model_id,
            model_version_id=model_version_id,
            project_id=project_id,
            released_at=released_at,
            released_by=released_by,
            superseded_at=superseded_at,
        )

        model_release_read.additional_properties = d
        return model_release_read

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
