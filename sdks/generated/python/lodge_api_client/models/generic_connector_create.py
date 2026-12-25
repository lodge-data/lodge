from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.connection_access import ConnectionAccess
    from ..models.generic_connector_create_config import GenericConnectorCreateConfig
    from ..models.generic_connector_create_credentials import GenericConnectorCreateCredentials


T = TypeVar("T", bound="GenericConnectorCreate")


@_attrs_define
class GenericConnectorCreate:
    """Request body for `POST /api/connectors`.

    OAuth connectors bind a signed-in account; other connectors may provide
    credentials or reuse an existing authorized account.

        Attributes:
            connector_type (str):
            display_name (str):
            project_id (UUID):
            access (ConnectionAccess | Unset):
            account_id (None | Unset | UUID):
            config (GenericConnectorCreateConfig | Unset):
            credentials (GenericConnectorCreateCredentials | Unset):
            reuse_credentials_from_connector_id (None | Unset | UUID):
    """

    connector_type: str
    display_name: str
    project_id: UUID
    access: ConnectionAccess | Unset = UNSET
    account_id: None | Unset | UUID = UNSET
    config: GenericConnectorCreateConfig | Unset = UNSET
    credentials: GenericConnectorCreateCredentials | Unset = UNSET
    reuse_credentials_from_connector_id: None | Unset | UUID = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        connector_type = self.connector_type

        display_name = self.display_name

        project_id = str(self.project_id)

        access: dict[str, Any] | Unset = UNSET
        if not isinstance(self.access, Unset):
            access = self.access.to_dict()

        account_id: None | str | Unset
        if isinstance(self.account_id, Unset):
            account_id = UNSET
        elif isinstance(self.account_id, UUID):
            account_id = str(self.account_id)
        else:
            account_id = self.account_id

        config: dict[str, Any] | Unset = UNSET
        if not isinstance(self.config, Unset):
            config = self.config.to_dict()

        credentials: dict[str, Any] | Unset = UNSET
        if not isinstance(self.credentials, Unset):
            credentials = self.credentials.to_dict()

        reuse_credentials_from_connector_id: None | str | Unset
        if isinstance(self.reuse_credentials_from_connector_id, Unset):
            reuse_credentials_from_connector_id = UNSET
        elif isinstance(self.reuse_credentials_from_connector_id, UUID):
            reuse_credentials_from_connector_id = str(self.reuse_credentials_from_connector_id)
        else:
            reuse_credentials_from_connector_id = self.reuse_credentials_from_connector_id

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "connector_type": connector_type,
                "display_name": display_name,
                "project_id": project_id,
            }
        )
        if access is not UNSET:
            field_dict["access"] = access
        if account_id is not UNSET:
            field_dict["account_id"] = account_id
        if config is not UNSET:
            field_dict["config"] = config
        if credentials is not UNSET:
            field_dict["credentials"] = credentials
        if reuse_credentials_from_connector_id is not UNSET:
            field_dict["reuse_credentials_from_connector_id"] = reuse_credentials_from_connector_id

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.connection_access import ConnectionAccess  # noqa: PLC0415
        from ..models.generic_connector_create_config import GenericConnectorCreateConfig  # noqa: PLC0415
        from ..models.generic_connector_create_credentials import GenericConnectorCreateCredentials  # noqa: PLC0415

        d = dict(src_dict)
        connector_type = d.pop("connector_type")

        display_name = d.pop("display_name")

        project_id = UUID(d.pop("project_id"))

        _access = d.pop("access", UNSET)
        access: ConnectionAccess | Unset
        if isinstance(_access, Unset):
            access = UNSET
        else:
            access = ConnectionAccess.from_dict(_access)

        def _parse_account_id(data: object) -> None | Unset | UUID:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                account_id_type_0 = UUID(data)

                return account_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | UUID, data)

        account_id = _parse_account_id(d.pop("account_id", UNSET))

        _config = d.pop("config", UNSET)
        config: GenericConnectorCreateConfig | Unset
        if isinstance(_config, Unset):
            config = UNSET
        else:
            config = GenericConnectorCreateConfig.from_dict(_config)

        _credentials = d.pop("credentials", UNSET)
        credentials: GenericConnectorCreateCredentials | Unset
        if isinstance(_credentials, Unset):
            credentials = UNSET
        else:
            credentials = GenericConnectorCreateCredentials.from_dict(_credentials)

        def _parse_reuse_credentials_from_connector_id(data: object) -> None | Unset | UUID:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                reuse_credentials_from_connector_id_type_0 = UUID(data)

                return reuse_credentials_from_connector_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | UUID, data)

        reuse_credentials_from_connector_id = _parse_reuse_credentials_from_connector_id(
            d.pop("reuse_credentials_from_connector_id", UNSET)
        )

        generic_connector_create = cls(
            connector_type=connector_type,
            display_name=display_name,
            project_id=project_id,
            access=access,
            account_id=account_id,
            config=config,
            credentials=credentials,
            reuse_credentials_from_connector_id=reuse_credentials_from_connector_id,
        )

        generic_connector_create.additional_properties = d
        return generic_connector_create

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
