from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

if TYPE_CHECKING:
    from ..models.access_input_approval import AccessInputApproval
    from ..models.access_rule_outline import AccessRuleOutline
    from ..models.access_setup_rule_definition import AccessSetupRuleDefinition


T = TypeVar("T", bound="AccessSetupRule")


@_attrs_define
class AccessSetupRule:
    """
    Attributes:
        applied (bool): Whether this version has reached every record and person.
        definition (AccessSetupRuleDefinition): The rule as create_rule and update_rule accept it.
        description (str): What the rule does, in one sentence.
        enabled (bool):
        id (UUID):
        input_approval (AccessInputApproval): Whether a person approved what a data-reading rule reads.
        kind (str):
        managed_for (None | str):
        name (str):
        outline (AccessRuleOutline | None):
        version (int):
    """

    applied: bool
    definition: AccessSetupRuleDefinition
    description: str
    enabled: bool
    id: UUID
    input_approval: AccessInputApproval
    kind: str
    managed_for: None | str
    name: str
    outline: AccessRuleOutline | None
    version: int
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        from ..models.access_rule_outline import AccessRuleOutline  # noqa: PLC0415

        applied = self.applied

        definition = self.definition.to_dict()

        description = self.description

        enabled = self.enabled

        id = str(self.id)

        input_approval = self.input_approval.to_dict()

        kind = self.kind

        managed_for: None | str
        managed_for = self.managed_for

        name = self.name

        outline: dict[str, Any] | None
        if isinstance(self.outline, AccessRuleOutline):
            outline = self.outline.to_dict()
        else:
            outline = self.outline

        version = self.version

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "applied": applied,
                "definition": definition,
                "description": description,
                "enabled": enabled,
                "id": id,
                "input_approval": input_approval,
                "kind": kind,
                "managed_for": managed_for,
                "name": name,
                "outline": outline,
                "version": version,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.access_input_approval import AccessInputApproval  # noqa: PLC0415
        from ..models.access_rule_outline import AccessRuleOutline  # noqa: PLC0415
        from ..models.access_setup_rule_definition import AccessSetupRuleDefinition  # noqa: PLC0415

        d = dict(src_dict)
        applied = d.pop("applied")

        definition = AccessSetupRuleDefinition.from_dict(d.pop("definition"))

        description = d.pop("description")

        enabled = d.pop("enabled")

        id = UUID(d.pop("id"))

        input_approval = AccessInputApproval.from_dict(d.pop("input_approval"))

        kind = d.pop("kind")

        def _parse_managed_for(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        managed_for = _parse_managed_for(d.pop("managed_for"))

        name = d.pop("name")

        def _parse_outline(data: object) -> AccessRuleOutline | None:
            if data is None:
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                outline_type_0 = AccessRuleOutline.from_dict(data)

                return outline_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(AccessRuleOutline | None, data)

        outline = _parse_outline(d.pop("outline"))

        version = d.pop("version")

        access_setup_rule = cls(
            applied=applied,
            definition=definition,
            description=description,
            enabled=enabled,
            id=id,
            input_approval=input_approval,
            kind=kind,
            managed_for=managed_for,
            name=name,
            outline=outline,
            version=version,
        )

        access_setup_rule.additional_properties = d
        return access_setup_rule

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
