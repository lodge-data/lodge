from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

T = TypeVar("T", bound="AccessChangePersonCounts")


@_attrs_define
class AccessChangePersonCounts:
    """What one person sees of one kind of record, before and after the change.

    Attributes:
        after (int):
        after_digest (str):
        before (int):
        gained (list[str]): Ids of the records this person starts seeing.
        lost (list[str]): Ids of the records this person stops seeing.
        total (int):
    """

    after: int
    after_digest: str
    before: int
    gained: list[str]
    lost: list[str]
    total: int
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        after = self.after

        after_digest = self.after_digest

        before = self.before

        gained = self.gained

        lost = self.lost

        total = self.total

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "after": after,
                "after_digest": after_digest,
                "before": before,
                "gained": gained,
                "lost": lost,
                "total": total,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        after = d.pop("after")

        after_digest = d.pop("after_digest")

        before = d.pop("before")

        gained = cast(list[str], d.pop("gained"))

        lost = cast(list[str], d.pop("lost"))

        total = d.pop("total")

        access_change_person_counts = cls(
            after=after,
            after_digest=after_digest,
            before=before,
            gained=gained,
            lost=lost,
            total=total,
        )

        access_change_person_counts.additional_properties = d
        return access_change_person_counts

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
