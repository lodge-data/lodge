from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar, cast

from attrs import define as _attrs_define

from ..types import UNSET, Unset

T = TypeVar("T", bound="RelationshipSpec")


@_attrs_define
class RelationshipSpec:
    """An edge from this stream's entity to the entity named by a field.

    The named entity is looked up by identity in ``target_stream`` first, then in each of
    ``fallback_streams`` in order, and the first stream that holds it wins. A part's station
    is a machine when the id is a machine and a location otherwise, with no duplicate identity.

        Attributes:
            field (str):
            relationship_type (str):
            target_stream (str):
            display_name (None | str | Unset):
            fallback_streams (list[str] | Unset):
    """

    field: str
    relationship_type: str
    target_stream: str
    display_name: None | str | Unset = UNSET
    fallback_streams: list[str] | Unset = UNSET

    def to_dict(self) -> dict[str, Any]:
        field = self.field

        relationship_type = self.relationship_type

        target_stream = self.target_stream

        display_name: None | str | Unset
        if isinstance(self.display_name, Unset):
            display_name = UNSET
        else:
            display_name = self.display_name

        fallback_streams: list[str] | Unset = UNSET
        if not isinstance(self.fallback_streams, Unset):
            fallback_streams = self.fallback_streams

        field_dict: dict[str, Any] = {}

        field_dict.update(
            {
                "field": field,
                "relationship_type": relationship_type,
                "target_stream": target_stream,
            }
        )
        if display_name is not UNSET:
            field_dict["display_name"] = display_name
        if fallback_streams is not UNSET:
            field_dict["fallback_streams"] = fallback_streams

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        field = d.pop("field")

        relationship_type = d.pop("relationship_type")

        target_stream = d.pop("target_stream")

        def _parse_display_name(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        display_name = _parse_display_name(d.pop("display_name", UNSET))

        fallback_streams = cast(list[str], d.pop("fallback_streams", UNSET))

        relationship_spec = cls(
            field=field,
            relationship_type=relationship_type,
            target_stream=target_stream,
            display_name=display_name,
            fallback_streams=fallback_streams,
        )

        return relationship_spec
