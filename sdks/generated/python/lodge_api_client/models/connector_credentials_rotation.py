from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.connector_credentials_rotation_auth_settings_type_0 import (
        ConnectorCredentialsRotationAuthSettingsType0,
    )
    from ..models.connector_credentials_rotation_credentials import ConnectorCredentialsRotationCredentials


T = TypeVar("T", bound="ConnectorCredentialsRotation")


@_attrs_define
class ConnectorCredentialsRotation:
    """Request body for `POST /api/connectors/{id}/credentials`.

    Attributes:
        credentials (ConnectorCredentialsRotationCredentials): New secret values. Never echoed back, logged, or audited.
        auth_settings (ConnectorCredentialsRotationAuthSettingsType0 | None | Unset): Non-secret sign-in settings to
            change with the credentials, such as the header an API key is sent in. Only the connector type's sign-in keys
            (`auth` in its spec) are accepted; null or an empty string clears one.
        keep_existing (bool | Unset): Keep the stored value of every credential not sent, so one secret can be replaced
            without re-entering the others. False replaces them all. Default: False.
    """

    credentials: ConnectorCredentialsRotationCredentials
    auth_settings: ConnectorCredentialsRotationAuthSettingsType0 | None | Unset = UNSET
    keep_existing: bool | Unset = False
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        from ..models.connector_credentials_rotation_auth_settings_type_0 import (
            ConnectorCredentialsRotationAuthSettingsType0,  # noqa: PLC0415
        )

        credentials = self.credentials.to_dict()

        auth_settings: dict[str, Any] | None | Unset
        if isinstance(self.auth_settings, Unset):
            auth_settings = UNSET
        elif isinstance(self.auth_settings, ConnectorCredentialsRotationAuthSettingsType0):
            auth_settings = self.auth_settings.to_dict()
        else:
            auth_settings = self.auth_settings

        keep_existing = self.keep_existing

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "credentials": credentials,
            }
        )
        if auth_settings is not UNSET:
            field_dict["auth_settings"] = auth_settings
        if keep_existing is not UNSET:
            field_dict["keep_existing"] = keep_existing

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.connector_credentials_rotation_auth_settings_type_0 import (
            ConnectorCredentialsRotationAuthSettingsType0,  # noqa: PLC0415
        )
        from ..models.connector_credentials_rotation_credentials import ConnectorCredentialsRotationCredentials  # noqa: PLC0415

        d = dict(src_dict)
        credentials = ConnectorCredentialsRotationCredentials.from_dict(d.pop("credentials"))

        def _parse_auth_settings(data: object) -> ConnectorCredentialsRotationAuthSettingsType0 | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                auth_settings_type_0 = ConnectorCredentialsRotationAuthSettingsType0.from_dict(data)

                return auth_settings_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(ConnectorCredentialsRotationAuthSettingsType0 | None | Unset, data)

        auth_settings = _parse_auth_settings(d.pop("auth_settings", UNSET))

        keep_existing = d.pop("keep_existing", UNSET)

        connector_credentials_rotation = cls(
            credentials=credentials,
            auth_settings=auth_settings,
            keep_existing=keep_existing,
        )

        connector_credentials_rotation.additional_properties = d
        return connector_credentials_rotation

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
