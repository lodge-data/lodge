from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Literal, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define

from ..models.set_person_links_principal_kind import SetPersonLinksPrincipalKind
from ..types import UNSET, Unset

T = TypeVar("T", bound="SetPersonLinks")


@_attrs_define
class SetPersonLinks:
    """The complete list of records that represent this person (a coach's staff record).

    Attributes:
        entity_ids (list[UUID]):
        op (Literal['set_person_links']):  Default: 'set_person_links'.
        principal_id (str):
        principal_kind (SetPersonLinksPrincipalKind | Unset):  Default: SetPersonLinksPrincipalKind.USER.
    """

    entity_ids: list[UUID]
    principal_id: str
    op: Literal["set_person_links"] = "set_person_links"
    principal_kind: SetPersonLinksPrincipalKind | Unset = SetPersonLinksPrincipalKind.USER

    def to_dict(self) -> dict[str, Any]:
        entity_ids = []
        for entity_ids_item_data in self.entity_ids:
            entity_ids_item = str(entity_ids_item_data)
            entity_ids.append(entity_ids_item)

        op = self.op

        principal_id = self.principal_id

        principal_kind: str | Unset = UNSET
        if not isinstance(self.principal_kind, Unset):
            principal_kind = self.principal_kind.value

        field_dict: dict[str, Any] = {}

        field_dict.update(
            {
                "entity_ids": entity_ids,
                "op": op,
                "principal_id": principal_id,
            }
        )
        if principal_kind is not UNSET:
            field_dict["principal_kind"] = principal_kind

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        entity_ids = []
        _entity_ids = d.pop("entity_ids")
        for entity_ids_item_data in _entity_ids:
            entity_ids_item = UUID(entity_ids_item_data)

            entity_ids.append(entity_ids_item)

        op = cast(Literal["set_person_links"], d.pop("op"))
        if op != "set_person_links":
            raise ValueError(f"op must match const 'set_person_links', got '{op}'")

        principal_id = d.pop("principal_id")

        _principal_kind = d.pop("principal_kind", UNSET)
        principal_kind: SetPersonLinksPrincipalKind | Unset
        if isinstance(_principal_kind, Unset):
            principal_kind = UNSET
        else:
            principal_kind = SetPersonLinksPrincipalKind(_principal_kind)

        set_person_links = cls(
            entity_ids=entity_ids,
            op=op,
            principal_id=principal_id,
            principal_kind=principal_kind,
        )

        return set_person_links
