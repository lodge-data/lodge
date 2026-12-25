from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast

from attrs import define as _attrs_define

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.public_app_sign_in_settings_jwks_type_0 import PublicAppSignInSettingsJwksType0
    from ..models.public_app_sign_in_settings_provider_input import PublicAppSignInSettingsProviderInput


T = TypeVar("T", bound="PublicAppSignInSettings")


@_attrs_define
class PublicAppSignInSettings:
    """How the app's users sign in and how their tokens are verified.

    Attributes:
        audiences (list[str]):
        issuer (str):
        algorithms (list[str] | None | Unset):
        claims (list[str] | None | Unset):
        clock_skew_seconds (int | Unset):  Default: 60.
        embed_origins (list[str] | Unset):
        jwks (None | PublicAppSignInSettingsJwksType0 | Unset):
        jwks_url (None | str | Unset):
        key_source (str | Unset):  Default: 'jwks_url'.
        provider (str | Unset):  Default: 'custom'.
        provider_input (PublicAppSignInSettingsProviderInput | Unset):
        shared_secret (None | str | Unset):
        sign_in_url (None | str | Unset):
    """

    audiences: list[str]
    issuer: str
    algorithms: list[str] | None | Unset = UNSET
    claims: list[str] | None | Unset = UNSET
    clock_skew_seconds: int | Unset = 60
    embed_origins: list[str] | Unset = UNSET
    jwks: None | PublicAppSignInSettingsJwksType0 | Unset = UNSET
    jwks_url: None | str | Unset = UNSET
    key_source: str | Unset = "jwks_url"
    provider: str | Unset = "custom"
    provider_input: PublicAppSignInSettingsProviderInput | Unset = UNSET
    shared_secret: None | str | Unset = UNSET
    sign_in_url: None | str | Unset = UNSET

    def to_dict(self) -> dict[str, Any]:
        from ..models.public_app_sign_in_settings_jwks_type_0 import PublicAppSignInSettingsJwksType0  # noqa: PLC0415

        audiences = self.audiences

        issuer = self.issuer

        algorithms: list[str] | None | Unset
        if isinstance(self.algorithms, Unset):
            algorithms = UNSET
        elif isinstance(self.algorithms, list):
            algorithms = self.algorithms

        else:
            algorithms = self.algorithms

        claims: list[str] | None | Unset
        if isinstance(self.claims, Unset):
            claims = UNSET
        elif isinstance(self.claims, list):
            claims = self.claims

        else:
            claims = self.claims

        clock_skew_seconds = self.clock_skew_seconds

        embed_origins: list[str] | Unset = UNSET
        if not isinstance(self.embed_origins, Unset):
            embed_origins = self.embed_origins

        jwks: dict[str, Any] | None | Unset
        if isinstance(self.jwks, Unset):
            jwks = UNSET
        elif isinstance(self.jwks, PublicAppSignInSettingsJwksType0):
            jwks = self.jwks.to_dict()
        else:
            jwks = self.jwks

        jwks_url: None | str | Unset
        if isinstance(self.jwks_url, Unset):
            jwks_url = UNSET
        else:
            jwks_url = self.jwks_url

        key_source = self.key_source

        provider = self.provider

        provider_input: dict[str, Any] | Unset = UNSET
        if not isinstance(self.provider_input, Unset):
            provider_input = self.provider_input.to_dict()

        shared_secret: None | str | Unset
        if isinstance(self.shared_secret, Unset):
            shared_secret = UNSET
        else:
            shared_secret = self.shared_secret

        sign_in_url: None | str | Unset
        if isinstance(self.sign_in_url, Unset):
            sign_in_url = UNSET
        else:
            sign_in_url = self.sign_in_url

        field_dict: dict[str, Any] = {}

        field_dict.update(
            {
                "audiences": audiences,
                "issuer": issuer,
            }
        )
        if algorithms is not UNSET:
            field_dict["algorithms"] = algorithms
        if claims is not UNSET:
            field_dict["claims"] = claims
        if clock_skew_seconds is not UNSET:
            field_dict["clock_skew_seconds"] = clock_skew_seconds
        if embed_origins is not UNSET:
            field_dict["embed_origins"] = embed_origins
        if jwks is not UNSET:
            field_dict["jwks"] = jwks
        if jwks_url is not UNSET:
            field_dict["jwks_url"] = jwks_url
        if key_source is not UNSET:
            field_dict["key_source"] = key_source
        if provider is not UNSET:
            field_dict["provider"] = provider
        if provider_input is not UNSET:
            field_dict["provider_input"] = provider_input
        if shared_secret is not UNSET:
            field_dict["shared_secret"] = shared_secret
        if sign_in_url is not UNSET:
            field_dict["sign_in_url"] = sign_in_url

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.public_app_sign_in_settings_jwks_type_0 import PublicAppSignInSettingsJwksType0  # noqa: PLC0415
        from ..models.public_app_sign_in_settings_provider_input import PublicAppSignInSettingsProviderInput  # noqa: PLC0415

        d = dict(src_dict)
        audiences = cast(list[str], d.pop("audiences"))

        issuer = d.pop("issuer")

        def _parse_algorithms(data: object) -> list[str] | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, list):
                    raise TypeError()
                algorithms_type_0 = cast(list[str], data)

                return algorithms_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(list[str] | None | Unset, data)

        algorithms = _parse_algorithms(d.pop("algorithms", UNSET))

        def _parse_claims(data: object) -> list[str] | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, list):
                    raise TypeError()
                claims_type_0 = cast(list[str], data)

                return claims_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(list[str] | None | Unset, data)

        claims = _parse_claims(d.pop("claims", UNSET))

        clock_skew_seconds = d.pop("clock_skew_seconds", UNSET)

        embed_origins = cast(list[str], d.pop("embed_origins", UNSET))

        def _parse_jwks(data: object) -> None | PublicAppSignInSettingsJwksType0 | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                jwks_type_0 = PublicAppSignInSettingsJwksType0.from_dict(data)

                return jwks_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | PublicAppSignInSettingsJwksType0 | Unset, data)

        jwks = _parse_jwks(d.pop("jwks", UNSET))

        def _parse_jwks_url(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        jwks_url = _parse_jwks_url(d.pop("jwks_url", UNSET))

        key_source = d.pop("key_source", UNSET)

        provider = d.pop("provider", UNSET)

        _provider_input = d.pop("provider_input", UNSET)
        provider_input: PublicAppSignInSettingsProviderInput | Unset
        if isinstance(_provider_input, Unset):
            provider_input = UNSET
        else:
            provider_input = PublicAppSignInSettingsProviderInput.from_dict(_provider_input)

        def _parse_shared_secret(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        shared_secret = _parse_shared_secret(d.pop("shared_secret", UNSET))

        def _parse_sign_in_url(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        sign_in_url = _parse_sign_in_url(d.pop("sign_in_url", UNSET))

        public_app_sign_in_settings = cls(
            audiences=audiences,
            issuer=issuer,
            algorithms=algorithms,
            claims=claims,
            clock_skew_seconds=clock_skew_seconds,
            embed_origins=embed_origins,
            jwks=jwks,
            jwks_url=jwks_url,
            key_source=key_source,
            provider=provider,
            provider_input=provider_input,
            shared_secret=shared_secret,
            sign_in_url=sign_in_url,
        )

        return public_app_sign_in_settings
