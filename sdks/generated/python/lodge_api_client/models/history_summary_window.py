from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import Any, TypeVar

from attrs import define as _attrs_define

T = TypeVar("T", bound="HistorySummaryWindow")


@_attrs_define
class HistorySummaryWindow:
    """
    Attributes:
        end (datetime.datetime):
        key (str):
        start (datetime.datetime):
    """

    end: datetime.datetime
    key: str
    start: datetime.datetime

    def to_dict(self) -> dict[str, Any]:
        end = self.end.isoformat()

        key = self.key

        start = self.start.isoformat()

        field_dict: dict[str, Any] = {}

        field_dict.update(
            {
                "end": end,
                "key": key,
                "start": start,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        end = datetime.datetime.fromisoformat(d.pop("end"))

        key = d.pop("key")

        start = datetime.datetime.fromisoformat(d.pop("start"))

        history_summary_window = cls(
            end=end,
            key=key,
            start=start,
        )

        return history_summary_window
