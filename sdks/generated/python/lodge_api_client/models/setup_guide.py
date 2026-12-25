from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

T = TypeVar("T", bound="SetupGuide")


@_attrs_define
class SetupGuide:
    """Plain-language steps that get a first-time user from zero to connected.

    Written for someone who has never opened the provider's admin pages: each
    step names where to click, what to copy, and which Lodge field it goes in.

        Attributes:
            steps (list[str]): Ordered, one action per step.
            console_label (None | str | Unset): Link text, e.g. "Open the Twilio Console".
            console_url (None | str | Unset): Where in the provider the first step starts.
    """

    steps: list[str]
    console_label: None | str | Unset = UNSET
    console_url: None | str | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        steps = self.steps

        console_label: None | str | Unset
        if isinstance(self.console_label, Unset):
            console_label = UNSET
        else:
            console_label = self.console_label

        console_url: None | str | Unset
        if isinstance(self.console_url, Unset):
            console_url = UNSET
        else:
            console_url = self.console_url

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "steps": steps,
            }
        )
        if console_label is not UNSET:
            field_dict["console_label"] = console_label
        if console_url is not UNSET:
            field_dict["console_url"] = console_url

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        steps = cast(list[str], d.pop("steps"))

        def _parse_console_label(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        console_label = _parse_console_label(d.pop("console_label", UNSET))

        def _parse_console_url(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        console_url = _parse_console_url(d.pop("console_url", UNSET))

        setup_guide = cls(
            steps=steps,
            console_label=console_label,
            console_url=console_url,
        )

        setup_guide.additional_properties = d
        return setup_guide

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
