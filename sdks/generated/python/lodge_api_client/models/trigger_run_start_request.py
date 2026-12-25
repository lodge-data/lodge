from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast

from attrs import define as _attrs_define

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.trigger_run_start_request_payload import TriggerRunStartRequestPayload


T = TypeVar("T", bound="TriggerRunStartRequest")


@_attrs_define
class TriggerRunStartRequest:
    """
    Attributes:
        payload (TriggerRunStartRequestPayload): Trigger inputs, validated against the trigger's payload_schema.
        event_id (None | str | Unset): Idempotency key. Re-sending the same id with the same inputs returns the original
            run; omit it to always start a new run.
    """

    payload: TriggerRunStartRequestPayload
    event_id: None | str | Unset = UNSET

    def to_dict(self) -> dict[str, Any]:
        payload = self.payload.to_dict()

        event_id: None | str | Unset
        if isinstance(self.event_id, Unset):
            event_id = UNSET
        else:
            event_id = self.event_id

        field_dict: dict[str, Any] = {}

        field_dict.update(
            {
                "payload": payload,
            }
        )
        if event_id is not UNSET:
            field_dict["event_id"] = event_id

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.trigger_run_start_request_payload import TriggerRunStartRequestPayload  # noqa: PLC0415

        d = dict(src_dict)
        payload = TriggerRunStartRequestPayload.from_dict(d.pop("payload"))

        def _parse_event_id(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        event_id = _parse_event_id(d.pop("event_id", UNSET))

        trigger_run_start_request = cls(
            payload=payload,
            event_id=event_id,
        )

        return trigger_run_start_request
