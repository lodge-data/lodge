from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..models.tree_node_kind import TreeNodeKind
from ..types import UNSET, Unset

T = TypeVar("T", bound="TreeNode")


@_attrs_define
class TreeNode:
    """
    Attributes:
        has_children (bool):
        id (UUID):
        name (str):
        parent_id (None | UUID):
        restricted (bool):
        kind (TreeNodeKind | Unset):  Default: TreeNodeKind.FOLDER.
    """

    has_children: bool
    id: UUID
    name: str
    parent_id: None | UUID
    restricted: bool
    kind: TreeNodeKind | Unset = TreeNodeKind.FOLDER
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        has_children = self.has_children

        id = str(self.id)

        name = self.name

        parent_id: None | str
        if isinstance(self.parent_id, UUID):
            parent_id = str(self.parent_id)
        else:
            parent_id = self.parent_id

        restricted = self.restricted

        kind: str | Unset = UNSET
        if not isinstance(self.kind, Unset):
            kind = self.kind.value

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "has_children": has_children,
                "id": id,
                "name": name,
                "parent_id": parent_id,
                "restricted": restricted,
            }
        )
        if kind is not UNSET:
            field_dict["kind"] = kind

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        has_children = d.pop("has_children")

        id = UUID(d.pop("id"))

        name = d.pop("name")

        def _parse_parent_id(data: object) -> None | UUID:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                parent_id_type_0 = UUID(data)

                return parent_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | UUID, data)

        parent_id = _parse_parent_id(d.pop("parent_id"))

        restricted = d.pop("restricted")

        _kind = d.pop("kind", UNSET)
        kind: TreeNodeKind | Unset
        if isinstance(_kind, Unset):
            kind = UNSET
        else:
            kind = TreeNodeKind(_kind)

        tree_node = cls(
            has_children=has_children,
            id=id,
            name=name,
            parent_id=parent_id,
            restricted=restricted,
            kind=kind,
        )

        tree_node.additional_properties = d
        return tree_node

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
