from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, Literal, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.create_rule_definition import CreateRuleDefinition


T = TypeVar("T", bound="CreateRule")


@_attrs_define
class CreateRule:
    """
    Attributes:
        definition (CreateRuleDefinition):
        name (str):
        op (Literal['create_rule']):  Default: 'create_rule'.
        enabled (bool | Unset):  Default: True.
        id (None | Unset | UUID):
    """

    definition: CreateRuleDefinition
    name: str
    op: Literal["create_rule"] = "create_rule"
    enabled: bool | Unset = True
    id: None | Unset | UUID = UNSET

    def to_dict(self) -> dict[str, Any]:
        definition = self.definition.to_dict()

        name = self.name

        op = self.op

        enabled = self.enabled

        id: None | str | Unset
        if isinstance(self.id, Unset):
            id = UNSET
        elif isinstance(self.id, UUID):
            id = str(self.id)
        else:
            id = self.id

        field_dict: dict[str, Any] = {}

        field_dict.update(
            {
                "definition": definition,
                "name": name,
                "op": op,
            }
        )
        if enabled is not UNSET:
            field_dict["enabled"] = enabled
        if id is not UNSET:
            field_dict["id"] = id

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.create_rule_definition import CreateRuleDefinition  # noqa: PLC0415

        d = dict(src_dict)
        definition = CreateRuleDefinition.from_dict(d.pop("definition"))

        name = d.pop("name")

        op = cast(Literal["create_rule"], d.pop("op"))
        if op != "create_rule":
            raise ValueError(f"op must match const 'create_rule', got '{op}'")

        enabled = d.pop("enabled", UNSET)

        def _parse_id(data: object) -> None | Unset | UUID:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                id_type_0 = UUID(data)

                return id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | UUID, data)

        id = _parse_id(d.pop("id", UNSET))

        create_rule = cls(
            definition=definition,
            name=name,
            op=op,
            enabled=enabled,
            id=id,
        )

        return create_rule
