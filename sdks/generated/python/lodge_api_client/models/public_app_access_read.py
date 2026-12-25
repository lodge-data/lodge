from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

if TYPE_CHECKING:
    from ..models.public_app_sign_in_read import PublicAppSignInRead


T = TypeVar("T", bound="PublicAppAccessRead")


@_attrs_define
class PublicAppAccessRead:
    """
    Attributes:
        mode (str):
        sign_in (None | PublicAppSignInRead):
    """

    mode: str
    sign_in: None | PublicAppSignInRead
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        from ..models.public_app_sign_in_read import PublicAppSignInRead  # noqa: PLC0415

        mode = self.mode

        sign_in: dict[str, Any] | None
        if isinstance(self.sign_in, PublicAppSignInRead):
            sign_in = self.sign_in.to_dict()
        else:
            sign_in = self.sign_in

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "mode": mode,
                "sign_in": sign_in,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.public_app_sign_in_read import PublicAppSignInRead  # noqa: PLC0415

        d = dict(src_dict)
        mode = d.pop("mode")

        def _parse_sign_in(data: object) -> None | PublicAppSignInRead:
            if data is None:
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                sign_in_type_0 = PublicAppSignInRead.from_dict(data)

                return sign_in_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | PublicAppSignInRead, data)

        sign_in = _parse_sign_in(d.pop("sign_in"))

        public_app_access_read = cls(
            mode=mode,
            sign_in=sign_in,
        )

        public_app_access_read.additional_properties = d
        return public_app_access_read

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
