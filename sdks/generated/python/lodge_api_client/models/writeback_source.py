from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.writeback_field import WritebackField


T = TypeVar("T", bound="WritebackSource")


@_attrs_define
class WritebackSource:
    """
    Attributes:
        fields (list[WritebackField]):
        key (str):
        kind (str):
        name (str):
        connection_id (None | Unset | UUID):
        url (None | str | Unset):
        waiting_edits (int | Unset):  Default: 0.
    """

    fields: list[WritebackField]
    key: str
    kind: str
    name: str
    connection_id: None | Unset | UUID = UNSET
    url: None | str | Unset = UNSET
    waiting_edits: int | Unset = 0
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        fields = []
        for fields_item_data in self.fields:
            fields_item = fields_item_data.to_dict()
            fields.append(fields_item)

        key = self.key

        kind = self.kind

        name = self.name

        connection_id: None | str | Unset
        if isinstance(self.connection_id, Unset):
            connection_id = UNSET
        elif isinstance(self.connection_id, UUID):
            connection_id = str(self.connection_id)
        else:
            connection_id = self.connection_id

        url: None | str | Unset
        if isinstance(self.url, Unset):
            url = UNSET
        else:
            url = self.url

        waiting_edits = self.waiting_edits

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "fields": fields,
                "key": key,
                "kind": kind,
                "name": name,
            }
        )
        if connection_id is not UNSET:
            field_dict["connection_id"] = connection_id
        if url is not UNSET:
            field_dict["url"] = url
        if waiting_edits is not UNSET:
            field_dict["waiting_edits"] = waiting_edits

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.writeback_field import WritebackField  # noqa: PLC0415

        d = dict(src_dict)
        fields = []
        _fields = d.pop("fields")
        for fields_item_data in _fields:
            fields_item = WritebackField.from_dict(fields_item_data)

            fields.append(fields_item)

        key = d.pop("key")

        kind = d.pop("kind")

        name = d.pop("name")

        def _parse_connection_id(data: object) -> None | Unset | UUID:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                connection_id_type_0 = UUID(data)

                return connection_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | UUID, data)

        connection_id = _parse_connection_id(d.pop("connection_id", UNSET))

        def _parse_url(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        url = _parse_url(d.pop("url", UNSET))

        waiting_edits = d.pop("waiting_edits", UNSET)

        writeback_source = cls(
            fields=fields,
            key=key,
            kind=kind,
            name=name,
            connection_id=connection_id,
            url=url,
            waiting_edits=waiting_edits,
        )

        writeback_source.additional_properties = d
        return writeback_source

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
