from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.operation_event_read_payload import OperationEventReadPayload


T = TypeVar("T", bound="OperationEventRead")


@_attrs_define
class OperationEventRead:
    """
    Attributes:
        actor_user_id (None | UUID):
        created_at (datetime.datetime):
        id (UUID):
        kind (str):
        operation_run_id (UUID):
        payload (OperationEventReadPayload):
        project_id (UUID):
        updated_at (datetime.datetime):
        actor_display_name (None | str | Unset):
        payload_withheld (bool | Unset):  Default: False.
    """

    actor_user_id: None | UUID
    created_at: datetime.datetime
    id: UUID
    kind: str
    operation_run_id: UUID
    payload: OperationEventReadPayload
    project_id: UUID
    updated_at: datetime.datetime
    actor_display_name: None | str | Unset = UNSET
    payload_withheld: bool | Unset = False
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        actor_user_id: None | str
        if isinstance(self.actor_user_id, UUID):
            actor_user_id = str(self.actor_user_id)
        else:
            actor_user_id = self.actor_user_id

        created_at = self.created_at.isoformat()

        id = str(self.id)

        kind = self.kind

        operation_run_id = str(self.operation_run_id)

        payload = self.payload.to_dict()

        project_id = str(self.project_id)

        updated_at = self.updated_at.isoformat()

        actor_display_name: None | str | Unset
        if isinstance(self.actor_display_name, Unset):
            actor_display_name = UNSET
        else:
            actor_display_name = self.actor_display_name

        payload_withheld = self.payload_withheld

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "actor_user_id": actor_user_id,
                "created_at": created_at,
                "id": id,
                "kind": kind,
                "operation_run_id": operation_run_id,
                "payload": payload,
                "project_id": project_id,
                "updated_at": updated_at,
            }
        )
        if actor_display_name is not UNSET:
            field_dict["actor_display_name"] = actor_display_name
        if payload_withheld is not UNSET:
            field_dict["payload_withheld"] = payload_withheld

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.operation_event_read_payload import OperationEventReadPayload  # noqa: PLC0415

        d = dict(src_dict)

        def _parse_actor_user_id(data: object) -> None | UUID:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                actor_user_id_type_0 = UUID(data)

                return actor_user_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | UUID, data)

        actor_user_id = _parse_actor_user_id(d.pop("actor_user_id"))

        created_at = datetime.datetime.fromisoformat(d.pop("created_at"))

        id = UUID(d.pop("id"))

        kind = d.pop("kind")

        operation_run_id = UUID(d.pop("operation_run_id"))

        payload = OperationEventReadPayload.from_dict(d.pop("payload"))

        project_id = UUID(d.pop("project_id"))

        updated_at = datetime.datetime.fromisoformat(d.pop("updated_at"))

        def _parse_actor_display_name(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        actor_display_name = _parse_actor_display_name(d.pop("actor_display_name", UNSET))

        payload_withheld = d.pop("payload_withheld", UNSET)

        operation_event_read = cls(
            actor_user_id=actor_user_id,
            created_at=created_at,
            id=id,
            kind=kind,
            operation_run_id=operation_run_id,
            payload=payload,
            project_id=project_id,
            updated_at=updated_at,
            actor_display_name=actor_display_name,
            payload_withheld=payload_withheld,
        )

        operation_event_read.additional_properties = d
        return operation_event_read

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
