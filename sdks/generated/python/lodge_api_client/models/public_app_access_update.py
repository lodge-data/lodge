from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast

from attrs import define as _attrs_define

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.public_app_sign_in_settings import PublicAppSignInSettings


T = TypeVar("T", bound="PublicAppAccessUpdate")


@_attrs_define
class PublicAppAccessUpdate:
    """
    Attributes:
        mode (str):
        acknowledge_anonymous (bool | Unset):  Default: False.
        sign_in (None | PublicAppSignInSettings | Unset):
    """

    mode: str
    acknowledge_anonymous: bool | Unset = False
    sign_in: None | PublicAppSignInSettings | Unset = UNSET

    def to_dict(self) -> dict[str, Any]:
        from ..models.public_app_sign_in_settings import PublicAppSignInSettings  # noqa: PLC0415

        mode = self.mode

        acknowledge_anonymous = self.acknowledge_anonymous

        sign_in: dict[str, Any] | None | Unset
        if isinstance(self.sign_in, Unset):
            sign_in = UNSET
        elif isinstance(self.sign_in, PublicAppSignInSettings):
            sign_in = self.sign_in.to_dict()
        else:
            sign_in = self.sign_in

        field_dict: dict[str, Any] = {}

        field_dict.update(
            {
                "mode": mode,
            }
        )
        if acknowledge_anonymous is not UNSET:
            field_dict["acknowledge_anonymous"] = acknowledge_anonymous
        if sign_in is not UNSET:
            field_dict["sign_in"] = sign_in

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.public_app_sign_in_settings import PublicAppSignInSettings  # noqa: PLC0415

        d = dict(src_dict)
        mode = d.pop("mode")

        acknowledge_anonymous = d.pop("acknowledge_anonymous", UNSET)

        def _parse_sign_in(data: object) -> None | PublicAppSignInSettings | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                if not isinstance(data, dict) or set(data) - {
                    "algorithms",
                    "audiences",
                    "claims",
                    "clock_skew_seconds",
                    "embed_origins",
                    "issuer",
                    "jwks",
                    "jwks_url",
                    "key_source",
                    "provider",
                    "provider_input",
                    "shared_secret",
                    "sign_in_url",
                }:
                    raise TypeError("Unexpected fields in closed response")
                if "algorithms" in data:
                    field_value = data["algorithms"]
                    if type(field_value) not in [list, type(None)]:
                        raise TypeError("Invalid response field type")
                if "audiences" not in data:
                    raise TypeError("Missing required response field")
                if "audiences" in data:
                    field_value = data["audiences"]
                    if type(field_value) not in [list]:
                        raise TypeError("Invalid response field type")
                if "claims" in data:
                    field_value = data["claims"]
                    if type(field_value) not in [list, type(None)]:
                        raise TypeError("Invalid response field type")
                if "clock_skew_seconds" in data:
                    field_value = data["clock_skew_seconds"]
                    if type(field_value) not in [int]:
                        raise TypeError("Invalid response field type")
                if "embed_origins" in data:
                    field_value = data["embed_origins"]
                    if type(field_value) not in [list]:
                        raise TypeError("Invalid response field type")
                if "issuer" not in data:
                    raise TypeError("Missing required response field")
                if "issuer" in data:
                    field_value = data["issuer"]
                    if type(field_value) not in [str]:
                        raise TypeError("Invalid response field type")
                if "jwks" in data:
                    field_value = data["jwks"]
                    if type(field_value) not in [dict, type(None)]:
                        raise TypeError("Invalid response field type")
                if "jwks_url" in data:
                    field_value = data["jwks_url"]
                    if type(field_value) not in [str, type(None)]:
                        raise TypeError("Invalid response field type")
                if "key_source" in data:
                    field_value = data["key_source"]
                    if type(field_value) not in [str]:
                        raise TypeError("Invalid response field type")
                if "provider" in data:
                    field_value = data["provider"]
                    if type(field_value) not in [str]:
                        raise TypeError("Invalid response field type")
                if "provider_input" in data:
                    field_value = data["provider_input"]
                    if type(field_value) not in [dict]:
                        raise TypeError("Invalid response field type")
                if "shared_secret" in data:
                    field_value = data["shared_secret"]
                    if type(field_value) not in [str, type(None)]:
                        raise TypeError("Invalid response field type")
                if "sign_in_url" in data:
                    field_value = data["sign_in_url"]
                    if type(field_value) not in [str, type(None)]:
                        raise TypeError("Invalid response field type")

                sign_in_type_0 = PublicAppSignInSettings.from_dict(data)

                return sign_in_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | PublicAppSignInSettings | Unset, data)

        sign_in = _parse_sign_in(d.pop("sign_in", UNSET))

        public_app_access_update = cls(
            mode=mode,
            acknowledge_anonymous=acknowledge_anonymous,
            sign_in=sign_in,
        )

        return public_app_access_update
