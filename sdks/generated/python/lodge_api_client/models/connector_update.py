from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast

from attrs import define as _attrs_define

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.connector_update_config_json_type_0 import ConnectorUpdateConfigJsonType0


T = TypeVar("T", bound="ConnectorUpdate")


@_attrs_define
class ConnectorUpdate:
    """A connection's name and settings. When it runs is decided by pipelines.

    Attributes:
        config_json (ConnectorUpdateConfigJsonType0 | None | Unset):
        display_name (None | str | Unset):
    """

    config_json: ConnectorUpdateConfigJsonType0 | None | Unset = UNSET
    display_name: None | str | Unset = UNSET

    def to_dict(self) -> dict[str, Any]:
        from ..models.connector_update_config_json_type_0 import ConnectorUpdateConfigJsonType0  # noqa: PLC0415

        config_json: dict[str, Any] | None | Unset
        if isinstance(self.config_json, Unset):
            config_json = UNSET
        elif isinstance(self.config_json, ConnectorUpdateConfigJsonType0):
            config_json = self.config_json.to_dict()
        else:
            config_json = self.config_json

        display_name: None | str | Unset
        if isinstance(self.display_name, Unset):
            display_name = UNSET
        else:
            display_name = self.display_name

        field_dict: dict[str, Any] = {}

        field_dict.update({})
        if config_json is not UNSET:
            field_dict["config_json"] = config_json
        if display_name is not UNSET:
            field_dict["display_name"] = display_name

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.connector_update_config_json_type_0 import ConnectorUpdateConfigJsonType0  # noqa: PLC0415

        d = dict(src_dict)

        def _parse_config_json(data: object) -> ConnectorUpdateConfigJsonType0 | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                config_json_type_0 = ConnectorUpdateConfigJsonType0.from_dict(data)

                return config_json_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(ConnectorUpdateConfigJsonType0 | None | Unset, data)

        config_json = _parse_config_json(d.pop("config_json", UNSET))

        def _parse_display_name(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        display_name = _parse_display_name(d.pop("display_name", UNSET))

        connector_update = cls(
            config_json=config_json,
            display_name=display_name,
        )

        return connector_update
