from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

T = TypeVar("T", bound="PublicAppDerivedSettings")


@_attrs_define
class PublicAppDerivedSettings:
    """
    Attributes:
        algorithms (list[str]):
        audiences (list[str]):
        claims (list[str]):
        issuer (None | str):
        jwks_url (None | str):
    """

    algorithms: list[str]
    audiences: list[str]
    claims: list[str]
    issuer: None | str
    jwks_url: None | str
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        algorithms = self.algorithms

        audiences = self.audiences

        claims = self.claims

        issuer: None | str
        issuer = self.issuer

        jwks_url: None | str
        jwks_url = self.jwks_url

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "algorithms": algorithms,
                "audiences": audiences,
                "claims": claims,
                "issuer": issuer,
                "jwks_url": jwks_url,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        algorithms = cast(list[str], d.pop("algorithms"))

        audiences = cast(list[str], d.pop("audiences"))

        claims = cast(list[str], d.pop("claims"))

        def _parse_issuer(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        issuer = _parse_issuer(d.pop("issuer"))

        def _parse_jwks_url(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        jwks_url = _parse_jwks_url(d.pop("jwks_url"))

        public_app_derived_settings = cls(
            algorithms=algorithms,
            audiences=audiences,
            claims=claims,
            issuer=issuer,
            jwks_url=jwks_url,
        )

        public_app_derived_settings.additional_properties = d
        return public_app_derived_settings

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
