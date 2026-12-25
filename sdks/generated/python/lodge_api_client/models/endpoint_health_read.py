from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..models.endpoint_health_read_status import EndpointHealthReadStatus
from ..models.endpoint_health_read_transport import EndpointHealthReadTransport

if TYPE_CHECKING:
    from ..models.endpoint_health_read_rejection_counts import EndpointHealthReadRejectionCounts


T = TypeVar("T", bound="EndpointHealthRead")


@_attrs_define
class EndpointHealthRead:
    """
    Attributes:
        connection_state (str):
        detail (str):
        last_connected_at (datetime.datetime | None):
        last_error (None | str):
        last_error_at (datetime.datetime | None):
        last_flush_at (datetime.datetime | None):
        last_message_at (datetime.datetime | None):
        messages_accepted (int):
        messages_duplicate (int):
        messages_ignored (int):
        messages_received (int):
        messages_rejected (int):
        rejection_counts (EndpointHealthReadRejectionCounts):
        status (EndpointHealthReadStatus):
        token_prefix (str):
        transport (EndpointHealthReadTransport):
    """

    connection_state: str
    detail: str
    last_connected_at: datetime.datetime | None
    last_error: None | str
    last_error_at: datetime.datetime | None
    last_flush_at: datetime.datetime | None
    last_message_at: datetime.datetime | None
    messages_accepted: int
    messages_duplicate: int
    messages_ignored: int
    messages_received: int
    messages_rejected: int
    rejection_counts: EndpointHealthReadRejectionCounts
    status: EndpointHealthReadStatus
    token_prefix: str
    transport: EndpointHealthReadTransport
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        connection_state = self.connection_state

        detail = self.detail

        last_connected_at: None | str
        if isinstance(self.last_connected_at, datetime.datetime):
            last_connected_at = self.last_connected_at.isoformat()
        else:
            last_connected_at = self.last_connected_at

        last_error: None | str
        last_error = self.last_error

        last_error_at: None | str
        if isinstance(self.last_error_at, datetime.datetime):
            last_error_at = self.last_error_at.isoformat()
        else:
            last_error_at = self.last_error_at

        last_flush_at: None | str
        if isinstance(self.last_flush_at, datetime.datetime):
            last_flush_at = self.last_flush_at.isoformat()
        else:
            last_flush_at = self.last_flush_at

        last_message_at: None | str
        if isinstance(self.last_message_at, datetime.datetime):
            last_message_at = self.last_message_at.isoformat()
        else:
            last_message_at = self.last_message_at

        messages_accepted = self.messages_accepted

        messages_duplicate = self.messages_duplicate

        messages_ignored = self.messages_ignored

        messages_received = self.messages_received

        messages_rejected = self.messages_rejected

        rejection_counts = self.rejection_counts.to_dict()

        status = self.status.value

        token_prefix = self.token_prefix

        transport = self.transport.value

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "connection_state": connection_state,
                "detail": detail,
                "last_connected_at": last_connected_at,
                "last_error": last_error,
                "last_error_at": last_error_at,
                "last_flush_at": last_flush_at,
                "last_message_at": last_message_at,
                "messages_accepted": messages_accepted,
                "messages_duplicate": messages_duplicate,
                "messages_ignored": messages_ignored,
                "messages_received": messages_received,
                "messages_rejected": messages_rejected,
                "rejection_counts": rejection_counts,
                "status": status,
                "token_prefix": token_prefix,
                "transport": transport,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.endpoint_health_read_rejection_counts import EndpointHealthReadRejectionCounts  # noqa: PLC0415

        d = dict(src_dict)
        connection_state = d.pop("connection_state")

        detail = d.pop("detail")

        def _parse_last_connected_at(data: object) -> datetime.datetime | None:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                last_connected_at_type_0 = datetime.datetime.fromisoformat(data)

                return last_connected_at_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None, data)

        last_connected_at = _parse_last_connected_at(d.pop("last_connected_at"))

        def _parse_last_error(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        last_error = _parse_last_error(d.pop("last_error"))

        def _parse_last_error_at(data: object) -> datetime.datetime | None:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                last_error_at_type_0 = datetime.datetime.fromisoformat(data)

                return last_error_at_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None, data)

        last_error_at = _parse_last_error_at(d.pop("last_error_at"))

        def _parse_last_flush_at(data: object) -> datetime.datetime | None:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                last_flush_at_type_0 = datetime.datetime.fromisoformat(data)

                return last_flush_at_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None, data)

        last_flush_at = _parse_last_flush_at(d.pop("last_flush_at"))

        def _parse_last_message_at(data: object) -> datetime.datetime | None:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                last_message_at_type_0 = datetime.datetime.fromisoformat(data)

                return last_message_at_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None, data)

        last_message_at = _parse_last_message_at(d.pop("last_message_at"))

        messages_accepted = d.pop("messages_accepted")

        messages_duplicate = d.pop("messages_duplicate")

        messages_ignored = d.pop("messages_ignored")

        messages_received = d.pop("messages_received")

        messages_rejected = d.pop("messages_rejected")

        rejection_counts = EndpointHealthReadRejectionCounts.from_dict(d.pop("rejection_counts"))

        status = EndpointHealthReadStatus(d.pop("status"))

        token_prefix = d.pop("token_prefix")

        transport = EndpointHealthReadTransport(d.pop("transport"))

        endpoint_health_read = cls(
            connection_state=connection_state,
            detail=detail,
            last_connected_at=last_connected_at,
            last_error=last_error,
            last_error_at=last_error_at,
            last_flush_at=last_flush_at,
            last_message_at=last_message_at,
            messages_accepted=messages_accepted,
            messages_duplicate=messages_duplicate,
            messages_ignored=messages_ignored,
            messages_received=messages_received,
            messages_rejected=messages_rejected,
            rejection_counts=rejection_counts,
            status=status,
            token_prefix=token_prefix,
            transport=transport,
        )

        endpoint_health_read.additional_properties = d
        return endpoint_health_read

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
