from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, Literal, TypeVar, cast

from attrs import define as _attrs_define

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.stream_spec import StreamSpec


T = TypeVar("T", bound="IntakeMapping")


@_attrs_define
class IntakeMapping:
    """
    Attributes:
        streams (list[StreamSpec]):
        allowed_groups (list[str] | Unset):
        version (Literal[1] | Unset):  Default: 1.
    """

    streams: list[StreamSpec]
    allowed_groups: list[str] | Unset = UNSET
    version: Literal[1] | Unset = 1

    def to_dict(self) -> dict[str, Any]:
        streams = []
        for streams_item_data in self.streams:
            streams_item = streams_item_data.to_dict()
            streams.append(streams_item)

        allowed_groups: list[str] | Unset = UNSET
        if not isinstance(self.allowed_groups, Unset):
            allowed_groups = self.allowed_groups

        version = self.version

        field_dict: dict[str, Any] = {}

        field_dict.update(
            {
                "streams": streams,
            }
        )
        if allowed_groups is not UNSET:
            field_dict["allowed_groups"] = allowed_groups
        if version is not UNSET:
            field_dict["version"] = version

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.stream_spec import StreamSpec  # noqa: PLC0415

        d = dict(src_dict)
        streams = []
        _streams = d.pop("streams")
        for streams_item_data in _streams:
            streams_item = StreamSpec.from_dict(streams_item_data)

            streams.append(streams_item)

        allowed_groups = cast(list[str], d.pop("allowed_groups", UNSET))

        version = cast(Literal[1] | Unset, d.pop("version", UNSET))
        if version != 1 and not isinstance(version, Unset):
            raise ValueError(f"version must match const 1, got '{version}'")

        intake_mapping = cls(
            streams=streams,
            allowed_groups=allowed_groups,
            version=version,
        )

        return intake_mapping
