from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

T = TypeVar("T", bound="GeoPlacementPageRead")


@_attrs_define
class GeoPlacementPageRead:
    """One slice of a resumable placement pass.

    Attributes:
        changed (int):
        done (bool):
        entity_type (str):
        next_cursor (None | UUID):
        placed (int):
    """

    changed: int
    done: bool
    entity_type: str
    next_cursor: None | UUID
    placed: int
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        changed = self.changed

        done = self.done

        entity_type = self.entity_type

        next_cursor: None | str
        if isinstance(self.next_cursor, UUID):
            next_cursor = str(self.next_cursor)
        else:
            next_cursor = self.next_cursor

        placed = self.placed

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "changed": changed,
                "done": done,
                "entity_type": entity_type,
                "next_cursor": next_cursor,
                "placed": placed,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        changed = d.pop("changed")

        done = d.pop("done")

        entity_type = d.pop("entity_type")

        def _parse_next_cursor(data: object) -> None | UUID:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                next_cursor_type_0 = UUID(data)

                return next_cursor_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | UUID, data)

        next_cursor = _parse_next_cursor(d.pop("next_cursor"))

        placed = d.pop("placed")

        geo_placement_page_read = cls(
            changed=changed,
            done=done,
            entity_type=entity_type,
            next_cursor=next_cursor,
            placed=placed,
        )

        geo_placement_page_read.additional_properties = d
        return geo_placement_page_read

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
