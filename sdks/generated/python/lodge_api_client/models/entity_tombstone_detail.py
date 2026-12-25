from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

T = TypeVar("T", bound="EntityTombstoneDetail")


@_attrs_define
class EntityTombstoneDetail:
    """What a deleted entity id answers with.

    Attributes:
        code (str): Always "entity_deleted".
        deleted_at (datetime.datetime):
        message (str):
        reason (str):
        requested_id (UUID):
        successor_id (None | Unset | UUID): The entity that took over. Null when none did or the caller cannot read it.
    """

    code: str
    deleted_at: datetime.datetime
    message: str
    reason: str
    requested_id: UUID
    successor_id: None | Unset | UUID = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        code = self.code

        deleted_at = self.deleted_at.isoformat()

        message = self.message

        reason = self.reason

        requested_id = str(self.requested_id)

        successor_id: None | str | Unset
        if isinstance(self.successor_id, Unset):
            successor_id = UNSET
        elif isinstance(self.successor_id, UUID):
            successor_id = str(self.successor_id)
        else:
            successor_id = self.successor_id

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "code": code,
                "deleted_at": deleted_at,
                "message": message,
                "reason": reason,
                "requested_id": requested_id,
            }
        )
        if successor_id is not UNSET:
            field_dict["successor_id"] = successor_id

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        code = d.pop("code")

        deleted_at = datetime.datetime.fromisoformat(d.pop("deleted_at"))

        message = d.pop("message")

        reason = d.pop("reason")

        requested_id = UUID(d.pop("requested_id"))

        def _parse_successor_id(data: object) -> None | Unset | UUID:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                successor_id_type_0 = UUID(data)

                return successor_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | UUID, data)

        successor_id = _parse_successor_id(d.pop("successor_id", UNSET))

        entity_tombstone_detail = cls(
            code=code,
            deleted_at=deleted_at,
            message=message,
            reason=reason,
            requested_id=requested_id,
            successor_id=successor_id,
        )

        entity_tombstone_detail.additional_properties = d
        return entity_tombstone_detail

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
