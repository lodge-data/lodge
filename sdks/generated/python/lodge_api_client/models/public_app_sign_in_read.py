from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

if TYPE_CHECKING:
    from ..models.public_app_sign_in_read_jwks_type_0 import PublicAppSignInReadJwksType0
    from ..models.public_app_sign_in_read_provider_input import PublicAppSignInReadProviderInput


T = TypeVar("T", bound="PublicAppSignInRead")


@_attrs_define
class PublicAppSignInRead:
    """
    Attributes:
        algorithms (list[str]):
        audiences (list[str]):
        claims (list[str]):
        clock_skew_seconds (int):
        embed_origins (list[str]):
        issuer (str):
        jwks (None | PublicAppSignInReadJwksType0):
        jwks_url (None | str):
        key_source (str):
        provider (str):
        provider_input (PublicAppSignInReadProviderInput):
        shared_secret_set (bool):
        sign_in_url (None | str):
    """

    algorithms: list[str]
    audiences: list[str]
    claims: list[str]
    clock_skew_seconds: int
    embed_origins: list[str]
    issuer: str
    jwks: None | PublicAppSignInReadJwksType0
    jwks_url: None | str
    key_source: str
    provider: str
    provider_input: PublicAppSignInReadProviderInput
    shared_secret_set: bool
    sign_in_url: None | str
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        from ..models.public_app_sign_in_read_jwks_type_0 import PublicAppSignInReadJwksType0  # noqa: PLC0415

        algorithms = self.algorithms

        audiences = self.audiences

        claims = self.claims

        clock_skew_seconds = self.clock_skew_seconds

        embed_origins = self.embed_origins

        issuer = self.issuer

        jwks: dict[str, Any] | None
        if isinstance(self.jwks, PublicAppSignInReadJwksType0):
            jwks = self.jwks.to_dict()
        else:
            jwks = self.jwks

        jwks_url: None | str
        jwks_url = self.jwks_url

        key_source = self.key_source

        provider = self.provider

        provider_input = self.provider_input.to_dict()

        shared_secret_set = self.shared_secret_set

        sign_in_url: None | str
        sign_in_url = self.sign_in_url

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "algorithms": algorithms,
                "audiences": audiences,
                "claims": claims,
                "clock_skew_seconds": clock_skew_seconds,
                "embed_origins": embed_origins,
                "issuer": issuer,
                "jwks": jwks,
                "jwks_url": jwks_url,
                "key_source": key_source,
                "provider": provider,
                "provider_input": provider_input,
                "shared_secret_set": shared_secret_set,
                "sign_in_url": sign_in_url,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.public_app_sign_in_read_jwks_type_0 import PublicAppSignInReadJwksType0  # noqa: PLC0415
        from ..models.public_app_sign_in_read_provider_input import PublicAppSignInReadProviderInput  # noqa: PLC0415

        d = dict(src_dict)
        algorithms = cast(list[str], d.pop("algorithms"))

        audiences = cast(list[str], d.pop("audiences"))

        claims = cast(list[str], d.pop("claims"))

        clock_skew_seconds = d.pop("clock_skew_seconds")

        embed_origins = cast(list[str], d.pop("embed_origins"))

        issuer = d.pop("issuer")

        def _parse_jwks(data: object) -> None | PublicAppSignInReadJwksType0:
            if data is None:
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                jwks_type_0 = PublicAppSignInReadJwksType0.from_dict(data)

                return jwks_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | PublicAppSignInReadJwksType0, data)

        jwks = _parse_jwks(d.pop("jwks"))

        def _parse_jwks_url(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        jwks_url = _parse_jwks_url(d.pop("jwks_url"))

        key_source = d.pop("key_source")

        provider = d.pop("provider")

        provider_input = PublicAppSignInReadProviderInput.from_dict(d.pop("provider_input"))

        shared_secret_set = d.pop("shared_secret_set")

        def _parse_sign_in_url(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        sign_in_url = _parse_sign_in_url(d.pop("sign_in_url"))

        public_app_sign_in_read = cls(
            algorithms=algorithms,
            audiences=audiences,
            claims=claims,
            clock_skew_seconds=clock_skew_seconds,
            embed_origins=embed_origins,
            issuer=issuer,
            jwks=jwks,
            jwks_url=jwks_url,
            key_source=key_source,
            provider=provider,
            provider_input=provider_input,
            shared_secret_set=shared_secret_set,
            sign_in_url=sign_in_url,
        )

        public_app_sign_in_read.additional_properties = d
        return public_app_sign_in_read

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
