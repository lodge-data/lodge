from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar

from attrs import define as _attrs_define

T = TypeVar("T", bound="TransitionSequence")


@_attrs_define
class TransitionSequence:
    """Properties that order an entity's memberships within a window.

    ``start`` and ``end`` bound each membership (the first observed ``start``
    value and the last observed ``end`` value). A move is sequenced only when the
    earlier membership's end is strictly before the later one's start.

        Attributes:
            end (str):
            start (str):
    """

    end: str
    start: str

    def to_dict(self) -> dict[str, Any]:
        end = self.end

        start = self.start

        field_dict: dict[str, Any] = {}

        field_dict.update(
            {
                "end": end,
                "start": start,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        end = d.pop("end")

        start = d.pop("start")

        transition_sequence = cls(
            end=end,
            start=start,
        )

        return transition_sequence
