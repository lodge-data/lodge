from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar

from attrs import define as _attrs_define
from attrs import field as _attrs_field

if TYPE_CHECKING:
    from ..models.auth_schemes_schemes import AuthSchemesSchemes


T = TypeVar("T", bound="AuthSchemes")


@_attrs_define
class AuthSchemes:
    """How a source with several sign-in schemes picks one.

    `selector` is the config_json key holding the chosen scheme; `schemes` maps
    each of its values to what that scheme needs. Sources with one fixed way to
    sign in leave `ConfigSpec.auth` unset and rely on `credentials_schema.required`.

        Attributes:
            schemes (AuthSchemesSchemes):
            selector (str): config_json key that names the scheme.
    """

    schemes: AuthSchemesSchemes
    selector: str
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        schemes = self.schemes.to_dict()

        selector = self.selector

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "schemes": schemes,
                "selector": selector,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.auth_schemes_schemes import AuthSchemesSchemes  # noqa: PLC0415

        d = dict(src_dict)
        schemes = AuthSchemesSchemes.from_dict(d.pop("schemes"))

        selector = d.pop("selector")

        auth_schemes = cls(
            schemes=schemes,
            selector=selector,
        )

        auth_schemes.additional_properties = d
        return auth_schemes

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
