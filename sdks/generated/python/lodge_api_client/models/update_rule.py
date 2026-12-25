from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, Literal, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.update_rule_definition_type_0 import UpdateRuleDefinitionType0


T = TypeVar("T", bound="UpdateRule")


@_attrs_define
class UpdateRule:
    """
    Attributes:
        expected_version (int):
        op (Literal['update_rule']):  Default: 'update_rule'.
        rule_id (UUID):
        definition (None | Unset | UpdateRuleDefinitionType0):
        enabled (bool | None | Unset):
        name (None | str | Unset):
    """

    expected_version: int
    rule_id: UUID
    op: Literal["update_rule"] = "update_rule"
    definition: None | Unset | UpdateRuleDefinitionType0 = UNSET
    enabled: bool | None | Unset = UNSET
    name: None | str | Unset = UNSET

    def to_dict(self) -> dict[str, Any]:
        from ..models.update_rule_definition_type_0 import UpdateRuleDefinitionType0  # noqa: PLC0415

        expected_version = self.expected_version

        op = self.op

        rule_id = str(self.rule_id)

        definition: dict[str, Any] | None | Unset
        if isinstance(self.definition, Unset):
            definition = UNSET
        elif isinstance(self.definition, UpdateRuleDefinitionType0):
            definition = self.definition.to_dict()
        else:
            definition = self.definition

        enabled: bool | None | Unset
        if isinstance(self.enabled, Unset):
            enabled = UNSET
        else:
            enabled = self.enabled

        name: None | str | Unset
        if isinstance(self.name, Unset):
            name = UNSET
        else:
            name = self.name

        field_dict: dict[str, Any] = {}

        field_dict.update(
            {
                "expected_version": expected_version,
                "op": op,
                "rule_id": rule_id,
            }
        )
        if definition is not UNSET:
            field_dict["definition"] = definition
        if enabled is not UNSET:
            field_dict["enabled"] = enabled
        if name is not UNSET:
            field_dict["name"] = name

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.update_rule_definition_type_0 import UpdateRuleDefinitionType0  # noqa: PLC0415

        d = dict(src_dict)
        expected_version = d.pop("expected_version")

        op = cast(Literal["update_rule"], d.pop("op"))
        if op != "update_rule":
            raise ValueError(f"op must match const 'update_rule', got '{op}'")

        rule_id = UUID(d.pop("rule_id"))

        def _parse_definition(data: object) -> None | Unset | UpdateRuleDefinitionType0:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                definition_type_0 = UpdateRuleDefinitionType0.from_dict(data)

                return definition_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | UpdateRuleDefinitionType0, data)

        definition = _parse_definition(d.pop("definition", UNSET))

        def _parse_enabled(data: object) -> bool | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(bool | None | Unset, data)

        enabled = _parse_enabled(d.pop("enabled", UNSET))

        def _parse_name(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        name = _parse_name(d.pop("name", UNSET))

        update_rule = cls(
            expected_version=expected_version,
            op=op,
            rule_id=rule_id,
            definition=definition,
            enabled=enabled,
            name=name,
        )

        return update_rule
