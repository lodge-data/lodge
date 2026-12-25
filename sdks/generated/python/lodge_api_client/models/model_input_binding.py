from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..models.model_input_binding_kind import ModelInputBindingKind
from ..models.model_input_binding_role import ModelInputBindingRole
from ..types import UNSET, Unset

T = TypeVar("T", bound="ModelInputBinding")


@_attrs_define
class ModelInputBinding:
    """One admitted input: a table snapshot, or (for a video events model) a project video.

    Attributes:
        role (ModelInputBindingRole):
        kind (ModelInputBindingKind | Unset):  Default: ModelInputBindingKind.DATATABLE.
        table_id (None | Unset | UUID):
        transaction_id (None | Unset | UUID):
        video_id (None | Unset | UUID):
    """

    role: ModelInputBindingRole
    kind: ModelInputBindingKind | Unset = ModelInputBindingKind.DATATABLE
    table_id: None | Unset | UUID = UNSET
    transaction_id: None | Unset | UUID = UNSET
    video_id: None | Unset | UUID = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        role = self.role.value

        kind: str | Unset = UNSET
        if not isinstance(self.kind, Unset):
            kind = self.kind.value

        table_id: None | str | Unset
        if isinstance(self.table_id, Unset):
            table_id = UNSET
        elif isinstance(self.table_id, UUID):
            table_id = str(self.table_id)
        else:
            table_id = self.table_id

        transaction_id: None | str | Unset
        if isinstance(self.transaction_id, Unset):
            transaction_id = UNSET
        elif isinstance(self.transaction_id, UUID):
            transaction_id = str(self.transaction_id)
        else:
            transaction_id = self.transaction_id

        video_id: None | str | Unset
        if isinstance(self.video_id, Unset):
            video_id = UNSET
        elif isinstance(self.video_id, UUID):
            video_id = str(self.video_id)
        else:
            video_id = self.video_id

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "role": role,
            }
        )
        if kind is not UNSET:
            field_dict["kind"] = kind
        if table_id is not UNSET:
            field_dict["table_id"] = table_id
        if transaction_id is not UNSET:
            field_dict["transaction_id"] = transaction_id
        if video_id is not UNSET:
            field_dict["video_id"] = video_id

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        role = ModelInputBindingRole(d.pop("role"))

        _kind = d.pop("kind", UNSET)
        kind: ModelInputBindingKind | Unset
        if isinstance(_kind, Unset):
            kind = UNSET
        else:
            kind = ModelInputBindingKind(_kind)

        def _parse_table_id(data: object) -> None | Unset | UUID:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                table_id_type_0 = UUID(data)

                return table_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | UUID, data)

        table_id = _parse_table_id(d.pop("table_id", UNSET))

        def _parse_transaction_id(data: object) -> None | Unset | UUID:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                transaction_id_type_0 = UUID(data)

                return transaction_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | UUID, data)

        transaction_id = _parse_transaction_id(d.pop("transaction_id", UNSET))

        def _parse_video_id(data: object) -> None | Unset | UUID:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                video_id_type_0 = UUID(data)

                return video_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | UUID, data)

        video_id = _parse_video_id(d.pop("video_id", UNSET))

        model_input_binding = cls(
            role=role,
            kind=kind,
            table_id=table_id,
            transaction_id=transaction_id,
            video_id=video_id,
        )

        model_input_binding.additional_properties = d
        return model_input_binding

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
