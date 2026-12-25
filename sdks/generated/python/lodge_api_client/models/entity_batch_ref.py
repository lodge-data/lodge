from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..models.entity_batch_ref_status import EntityBatchRefStatus
from ..types import UNSET, Unset

T = TypeVar("T", bound="EntityBatchRef")


@_attrs_define
class EntityBatchRef:
    """What one requested id resolved to.

    Attributes:
        requested_id (UUID):
        status (EntityBatchRefStatus): "live" (the id names a readable entity), "redirect" (merged away: `entity_id` is
            the survivor, whose row is in `items`), "tombstone" (deleted: `reason`, `successor_id` and `deleted_at`), or
            "not_found" (no readable entity; missing, hidden and archived-without-`include_all` look the same).
        deleted_at (datetime.datetime | None | Unset):
        entity_id (None | Unset | UUID): The entity that answers: the id itself, or its survivor.
        reason (None | str | Unset): Why the entity ended, for example `deleted_by_branch_merge`.
        successor_id (None | Unset | UUID): The entity that took over. Null when none did or the caller cannot read it.
    """

    requested_id: UUID
    status: EntityBatchRefStatus
    deleted_at: datetime.datetime | None | Unset = UNSET
    entity_id: None | Unset | UUID = UNSET
    reason: None | str | Unset = UNSET
    successor_id: None | Unset | UUID = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        requested_id = str(self.requested_id)

        status = self.status.value

        deleted_at: None | str | Unset
        if isinstance(self.deleted_at, Unset):
            deleted_at = UNSET
        elif isinstance(self.deleted_at, datetime.datetime):
            deleted_at = self.deleted_at.isoformat()
        else:
            deleted_at = self.deleted_at

        entity_id: None | str | Unset
        if isinstance(self.entity_id, Unset):
            entity_id = UNSET
        elif isinstance(self.entity_id, UUID):
            entity_id = str(self.entity_id)
        else:
            entity_id = self.entity_id

        reason: None | str | Unset
        if isinstance(self.reason, Unset):
            reason = UNSET
        else:
            reason = self.reason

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
                "requested_id": requested_id,
                "status": status,
            }
        )
        if deleted_at is not UNSET:
            field_dict["deleted_at"] = deleted_at
        if entity_id is not UNSET:
            field_dict["entity_id"] = entity_id
        if reason is not UNSET:
            field_dict["reason"] = reason
        if successor_id is not UNSET:
            field_dict["successor_id"] = successor_id

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        requested_id = UUID(d.pop("requested_id"))

        status = EntityBatchRefStatus(d.pop("status"))

        def _parse_deleted_at(data: object) -> datetime.datetime | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                deleted_at_type_0 = datetime.datetime.fromisoformat(data)

                return deleted_at_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None | Unset, data)

        deleted_at = _parse_deleted_at(d.pop("deleted_at", UNSET))

        def _parse_entity_id(data: object) -> None | Unset | UUID:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                entity_id_type_0 = UUID(data)

                return entity_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | UUID, data)

        entity_id = _parse_entity_id(d.pop("entity_id", UNSET))

        def _parse_reason(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        reason = _parse_reason(d.pop("reason", UNSET))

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

        entity_batch_ref = cls(
            requested_id=requested_id,
            status=status,
            deleted_at=deleted_at,
            entity_id=entity_id,
            reason=reason,
            successor_id=successor_id,
        )

        entity_batch_ref.additional_properties = d
        return entity_batch_ref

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
