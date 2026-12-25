from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar, cast

from attrs import define as _attrs_define

from ..models.selector_spec_kind import SelectorSpecKind
from ..types import UNSET, Unset

T = TypeVar("T", bound="SelectorSpec")


@_attrs_define
class SelectorSpec:
    """Which received messages feed a stream.

    Attributes:
        kind (SelectorSpecKind):
        event_id_field (str | Unset):  Default: 'eventId'.
        event_type_field (str | Unset):  Default: 'eventType'.
        event_types (list[str] | Unset):
        timestamp_fields (list[str] | Unset):
        topic (None | str | Unset):
        verbs (list[str] | Unset):
    """

    kind: SelectorSpecKind
    event_id_field: str | Unset = "eventId"
    event_type_field: str | Unset = "eventType"
    event_types: list[str] | Unset = UNSET
    timestamp_fields: list[str] | Unset = UNSET
    topic: None | str | Unset = UNSET
    verbs: list[str] | Unset = UNSET

    def to_dict(self) -> dict[str, Any]:
        kind = self.kind.value

        event_id_field = self.event_id_field

        event_type_field = self.event_type_field

        event_types: list[str] | Unset = UNSET
        if not isinstance(self.event_types, Unset):
            event_types = self.event_types

        timestamp_fields: list[str] | Unset = UNSET
        if not isinstance(self.timestamp_fields, Unset):
            timestamp_fields = self.timestamp_fields

        topic: None | str | Unset
        if isinstance(self.topic, Unset):
            topic = UNSET
        else:
            topic = self.topic

        verbs: list[str] | Unset = UNSET
        if not isinstance(self.verbs, Unset):
            verbs = self.verbs

        field_dict: dict[str, Any] = {}

        field_dict.update(
            {
                "kind": kind,
            }
        )
        if event_id_field is not UNSET:
            field_dict["event_id_field"] = event_id_field
        if event_type_field is not UNSET:
            field_dict["event_type_field"] = event_type_field
        if event_types is not UNSET:
            field_dict["event_types"] = event_types
        if timestamp_fields is not UNSET:
            field_dict["timestamp_fields"] = timestamp_fields
        if topic is not UNSET:
            field_dict["topic"] = topic
        if verbs is not UNSET:
            field_dict["verbs"] = verbs

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        kind = SelectorSpecKind(d.pop("kind"))

        event_id_field = d.pop("event_id_field", UNSET)

        event_type_field = d.pop("event_type_field", UNSET)

        event_types = cast(list[str], d.pop("event_types", UNSET))

        timestamp_fields = cast(list[str], d.pop("timestamp_fields", UNSET))

        def _parse_topic(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        topic = _parse_topic(d.pop("topic", UNSET))

        verbs = cast(list[str], d.pop("verbs", UNSET))

        selector_spec = cls(
            kind=kind,
            event_id_field=event_id_field,
            event_type_field=event_type_field,
            event_types=event_types,
            timestamp_fields=timestamp_fields,
            topic=topic,
            verbs=verbs,
        )

        return selector_spec
