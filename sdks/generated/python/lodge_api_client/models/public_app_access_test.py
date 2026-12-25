from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast

from attrs import define as _attrs_define

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.public_app_access_test_jwks_type_0 import PublicAppAccessTestJwksType0
    from ..models.public_app_access_test_provider_input import PublicAppAccessTestProviderInput


T = TypeVar("T", bound="PublicAppAccessTest")


@_attrs_define
class PublicAppAccessTest:
    """Settings to try. Leave the key location out to use what the preset derives.

    Attributes:
        jwks (None | PublicAppAccessTestJwksType0 | Unset):
        jwks_url (None | str | Unset):
        key_source (str | Unset):  Default: 'jwks_url'.
        provider (str | Unset):  Default: 'custom'.
        provider_input (PublicAppAccessTestProviderInput | Unset):
        shared_secret (None | str | Unset):
    """

    jwks: None | PublicAppAccessTestJwksType0 | Unset = UNSET
    jwks_url: None | str | Unset = UNSET
    key_source: str | Unset = "jwks_url"
    provider: str | Unset = "custom"
    provider_input: PublicAppAccessTestProviderInput | Unset = UNSET
    shared_secret: None | str | Unset = UNSET

    def to_dict(self) -> dict[str, Any]:
        from ..models.public_app_access_test_jwks_type_0 import PublicAppAccessTestJwksType0  # noqa: PLC0415

        jwks: dict[str, Any] | None | Unset
        if isinstance(self.jwks, Unset):
            jwks = UNSET
        elif isinstance(self.jwks, PublicAppAccessTestJwksType0):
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

        field_dict: dict[str, Any] = {}

        field_dict.update({})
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

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.public_app_access_test_jwks_type_0 import PublicAppAccessTestJwksType0  # noqa: PLC0415
        from ..models.public_app_access_test_provider_input import PublicAppAccessTestProviderInput  # noqa: PLC0415

        d = dict(src_dict)

        def _parse_jwks(data: object) -> None | PublicAppAccessTestJwksType0 | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                jwks_type_0 = PublicAppAccessTestJwksType0.from_dict(data)

                return jwks_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | PublicAppAccessTestJwksType0 | Unset, data)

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
        provider_input: PublicAppAccessTestProviderInput | Unset
        if isinstance(_provider_input, Unset):
            provider_input = UNSET
        else:
            provider_input = PublicAppAccessTestProviderInput.from_dict(_provider_input)

        def _parse_shared_secret(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        shared_secret = _parse_shared_secret(d.pop("shared_secret", UNSET))

        public_app_access_test = cls(
            jwks=jwks,
            jwks_url=jwks_url,
            key_source=key_source,
            provider=provider,
            provider_input=provider_input,
            shared_secret=shared_secret,
        )

        return public_app_access_test
