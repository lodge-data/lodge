from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar

from attrs import define as _attrs_define

T = TypeVar("T", bound="RasterOverlayLegendStop")


@_attrs_define
class RasterOverlayLegendStop:
    """
    Attributes:
        color (str):
        label (str):
    """

    color: str
    label: str

    def to_dict(self) -> dict[str, Any]:
        color = self.color

        label = self.label

        field_dict: dict[str, Any] = {}

        field_dict.update(
            {
                "color": color,
                "label": label,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        color = d.pop("color")

        label = d.pop("label")

        raster_overlay_legend_stop = cls(
            color=color,
            label=label,
        )

        return raster_overlay_legend_stop
