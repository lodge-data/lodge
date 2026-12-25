from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.resolution_cannot_link_rule_value_aliases_type_0 import ResolutionCannotLinkRuleValueAliasesType0


T = TypeVar("T", bound="ResolutionCannotLinkRule")


@_attrs_define
class ResolutionCannotLinkRule:
    """A rule that keeps two entities apart, optionally also used as a block.

    Attributes:
        blocking (bool | None | Unset):
        kind (None | str | Unset): conflicting_hard_identifier (namespaces) or conflicting_property (path). A
            conflicting_property rule with blocking true also pairs entities that share the property value.
        namespaces (list[str] | None | Unset):
        normalization (None | str | Unset): text (default), identifier, address, or location_name.
        path (Any | Unset): Property path for conflicting_property: a dotted string such as "team" or a list of keys.
        required (bool | None | Unset):
        value_aliases (None | ResolutionCannotLinkRuleValueAliasesType0 | Unset):
    """

    blocking: bool | None | Unset = UNSET
    kind: None | str | Unset = UNSET
    namespaces: list[str] | None | Unset = UNSET
    normalization: None | str | Unset = UNSET
    path: Any | Unset = UNSET
    required: bool | None | Unset = UNSET
    value_aliases: None | ResolutionCannotLinkRuleValueAliasesType0 | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        from ..models.resolution_cannot_link_rule_value_aliases_type_0 import ResolutionCannotLinkRuleValueAliasesType0  # noqa: PLC0415

        blocking: bool | None | Unset
        if isinstance(self.blocking, Unset):
            blocking = UNSET
        else:
            blocking = self.blocking

        kind: None | str | Unset
        if isinstance(self.kind, Unset):
            kind = UNSET
        else:
            kind = self.kind

        namespaces: list[str] | None | Unset
        if isinstance(self.namespaces, Unset):
            namespaces = UNSET
        elif isinstance(self.namespaces, list):
            namespaces = self.namespaces

        else:
            namespaces = self.namespaces

        normalization: None | str | Unset
        if isinstance(self.normalization, Unset):
            normalization = UNSET
        else:
            normalization = self.normalization

        path = self.path

        required: bool | None | Unset
        if isinstance(self.required, Unset):
            required = UNSET
        else:
            required = self.required

        value_aliases: dict[str, Any] | None | Unset
        if isinstance(self.value_aliases, Unset):
            value_aliases = UNSET
        elif isinstance(self.value_aliases, ResolutionCannotLinkRuleValueAliasesType0):
            value_aliases = self.value_aliases.to_dict()
        else:
            value_aliases = self.value_aliases

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update({})
        if blocking is not UNSET:
            field_dict["blocking"] = blocking
        if kind is not UNSET:
            field_dict["kind"] = kind
        if namespaces is not UNSET:
            field_dict["namespaces"] = namespaces
        if normalization is not UNSET:
            field_dict["normalization"] = normalization
        if path is not UNSET:
            field_dict["path"] = path
        if required is not UNSET:
            field_dict["required"] = required
        if value_aliases is not UNSET:
            field_dict["value_aliases"] = value_aliases

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.resolution_cannot_link_rule_value_aliases_type_0 import ResolutionCannotLinkRuleValueAliasesType0  # noqa: PLC0415

        d = dict(src_dict)

        def _parse_blocking(data: object) -> bool | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(bool | None | Unset, data)

        blocking = _parse_blocking(d.pop("blocking", UNSET))

        def _parse_kind(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        kind = _parse_kind(d.pop("kind", UNSET))

        def _parse_namespaces(data: object) -> list[str] | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, list):
                    raise TypeError()
                namespaces_type_0 = cast(list[str], data)

                return namespaces_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(list[str] | None | Unset, data)

        namespaces = _parse_namespaces(d.pop("namespaces", UNSET))

        def _parse_normalization(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        normalization = _parse_normalization(d.pop("normalization", UNSET))

        path = d.pop("path", UNSET)

        def _parse_required(data: object) -> bool | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(bool | None | Unset, data)

        required = _parse_required(d.pop("required", UNSET))

        def _parse_value_aliases(data: object) -> None | ResolutionCannotLinkRuleValueAliasesType0 | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                value_aliases_type_0 = ResolutionCannotLinkRuleValueAliasesType0.from_dict(data)

                return value_aliases_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | ResolutionCannotLinkRuleValueAliasesType0 | Unset, data)

        value_aliases = _parse_value_aliases(d.pop("value_aliases", UNSET))

        resolution_cannot_link_rule = cls(
            blocking=blocking,
            kind=kind,
            namespaces=namespaces,
            normalization=normalization,
            path=path,
            required=required,
            value_aliases=value_aliases,
        )

        resolution_cannot_link_rule.additional_properties = d
        return resolution_cannot_link_rule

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
