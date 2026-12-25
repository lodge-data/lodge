from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import Any, TypeVar

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..models.rejected_message_read_disposition import RejectedMessageReadDisposition
from ..models.rejected_message_read_transport import RejectedMessageReadTransport

T = TypeVar("T", bound="RejectedMessageRead")


@_attrs_define
class RejectedMessageRead:
    """
    Attributes:
        code (str):
        disposition (RejectedMessageReadDisposition):
        received_at (datetime.datetime):
        topic (str):
        transport (RejectedMessageReadTransport):
    """

    code: str
    disposition: RejectedMessageReadDisposition
    received_at: datetime.datetime
    topic: str
    transport: RejectedMessageReadTransport
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        code = self.code

        disposition = self.disposition.value

        received_at = self.received_at.isoformat()

        topic = self.topic

        transport = self.transport.value

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "code": code,
                "disposition": disposition,
                "received_at": received_at,
                "topic": topic,
                "transport": transport,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        code = d.pop("code")

        disposition = RejectedMessageReadDisposition(d.pop("disposition"))

        received_at = datetime.datetime.fromisoformat(d.pop("received_at"))

        topic = d.pop("topic")

        transport = RejectedMessageReadTransport(d.pop("transport"))

        rejected_message_read = cls(
            code=code,
            disposition=disposition,
            received_at=received_at,
            topic=topic,
            transport=transport,
        )

        rejected_message_read.additional_properties = d
        return rejected_message_read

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
