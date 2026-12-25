from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

T = TypeVar("T", bound="GatewayTokenIssued")


@_attrs_define
class GatewayTokenIssued:
    """
    Attributes:
        connector_id (UUID):
        ingest_path (str):
        token (str):
        token_prefix (str):
    """

    connector_id: UUID
    ingest_path: str
    token: str
    token_prefix: str
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        connector_id = str(self.connector_id)

        ingest_path = self.ingest_path

        token = self.token

        token_prefix = self.token_prefix

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "connector_id": connector_id,
                "ingest_path": ingest_path,
                "token": token,
                "token_prefix": token_prefix,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        connector_id = UUID(d.pop("connector_id"))

        ingest_path = d.pop("ingest_path")

        token = d.pop("token")

        token_prefix = d.pop("token_prefix")

        gateway_token_issued = cls(
            connector_id=connector_id,
            ingest_path=ingest_path,
            token=token,
            token_prefix=token_prefix,
        )

        gateway_token_issued.additional_properties = d
        return gateway_token_issued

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
