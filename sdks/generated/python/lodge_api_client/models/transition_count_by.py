from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast

from attrs import define as _attrs_define

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.transition_bin import TransitionBin


T = TypeVar("T", bound="TransitionCountBy")


@_attrs_define
class TransitionCountBy:
    """One dimension of a count tuple, evaluated on an entity's membership.

    ``field`` is the transition dimension or one of the carried ``values``.
    Without ``bins`` the raw value is the key. With ``bins`` the key is the
    label of the first containing bin. ``change`` compares the membership's
    value with the entity's last membership in the preceding requested window
    (value minus that earlier value) and requires ``bins``.

        Attributes:
            field (str):
            bins (list[TransitionBin] | None | Unset):
            change (bool | Unset):  Default: False.
    """

    field: str
    bins: list[TransitionBin] | None | Unset = UNSET
    change: bool | Unset = False

    def to_dict(self) -> dict[str, Any]:
        field = self.field

        bins: list[dict[str, Any]] | None | Unset
        if isinstance(self.bins, Unset):
            bins = UNSET
        elif isinstance(self.bins, list):
            bins = []
            for bins_type_0_item_data in self.bins:
                bins_type_0_item = bins_type_0_item_data.to_dict()
                bins.append(bins_type_0_item)

        else:
            bins = self.bins

        change = self.change

        field_dict: dict[str, Any] = {}

        field_dict.update(
            {
                "field": field,
            }
        )
        if bins is not UNSET:
            field_dict["bins"] = bins
        if change is not UNSET:
            field_dict["change"] = change

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.transition_bin import TransitionBin  # noqa: PLC0415

        d = dict(src_dict)
        field = d.pop("field")

        def _parse_bins(data: object) -> list[TransitionBin] | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, list):
                    raise TypeError()
                bins_type_0 = []
                _bins_type_0 = data
                for bins_type_0_item_data in _bins_type_0:
                    bins_type_0_item = TransitionBin.from_dict(bins_type_0_item_data)

                    bins_type_0.append(bins_type_0_item)

                return bins_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(list[TransitionBin] | None | Unset, data)

        bins = _parse_bins(d.pop("bins", UNSET))

        change = d.pop("change", UNSET)

        transition_count_by = cls(
            field=field,
            bins=bins,
            change=change,
        )

        return transition_count_by
