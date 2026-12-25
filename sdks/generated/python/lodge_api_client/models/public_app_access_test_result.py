from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.public_app_derived_settings import PublicAppDerivedSettings
    from ..models.public_app_signing_key_read import PublicAppSigningKeyRead


T = TypeVar("T", bound="PublicAppAccessTestResult")


@_attrs_define
class PublicAppAccessTestResult:
    """
    Attributes:
        derived (PublicAppDerivedSettings):
        keys (list[PublicAppSigningKeyRead]):
        ok (bool):
        error (None | str | Unset):
    """

    derived: PublicAppDerivedSettings
    keys: list[PublicAppSigningKeyRead]
    ok: bool
    error: None | str | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        derived = self.derived.to_dict()

        keys = []
        for keys_item_data in self.keys:
            keys_item = keys_item_data.to_dict()
            keys.append(keys_item)

        ok = self.ok

        error: None | str | Unset
        if isinstance(self.error, Unset):
            error = UNSET
        else:
            error = self.error

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "derived": derived,
                "keys": keys,
                "ok": ok,
            }
        )
        if error is not UNSET:
            field_dict["error"] = error

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.public_app_derived_settings import PublicAppDerivedSettings  # noqa: PLC0415
        from ..models.public_app_signing_key_read import PublicAppSigningKeyRead  # noqa: PLC0415

        d = dict(src_dict)
        derived = PublicAppDerivedSettings.from_dict(d.pop("derived"))

        keys = []
        _keys = d.pop("keys")
        for keys_item_data in _keys:
            keys_item = PublicAppSigningKeyRead.from_dict(keys_item_data)

            keys.append(keys_item)

        ok = d.pop("ok")

        def _parse_error(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        error = _parse_error(d.pop("error", UNSET))

        public_app_access_test_result = cls(
            derived=derived,
            keys=keys,
            ok=ok,
            error=error,
        )

        public_app_access_test_result.additional_properties = d
        return public_app_access_test_result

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
