from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

if TYPE_CHECKING:
    from ..models.endpoint_health_read import EndpointHealthRead


T = TypeVar("T", bound="EndpointRead")


@_attrs_define
class EndpointRead:
    """Where a gateway sends this connector's messages, and how receiving is going.

    Attributes:
        can_issue_token (bool):
        connector_id (UUID):
        health (EndpointHealthRead):
        ingest_path (str):
    """

    can_issue_token: bool
    connector_id: UUID
    health: EndpointHealthRead
    ingest_path: str
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        can_issue_token = self.can_issue_token

        connector_id = str(self.connector_id)

        health = self.health.to_dict()

        ingest_path = self.ingest_path

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "can_issue_token": can_issue_token,
                "connector_id": connector_id,
                "health": health,
                "ingest_path": ingest_path,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.endpoint_health_read import EndpointHealthRead  # noqa: PLC0415

        d = dict(src_dict)
        can_issue_token = d.pop("can_issue_token")

        connector_id = UUID(d.pop("connector_id"))

        health = EndpointHealthRead.from_dict(d.pop("health"))

        ingest_path = d.pop("ingest_path")

        endpoint_read = cls(
            can_issue_token=can_issue_token,
            connector_id=connector_id,
            health=health,
            ingest_path=ingest_path,
        )

        endpoint_read.additional_properties = d
        return endpoint_read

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
