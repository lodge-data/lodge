from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast

from attrs import define as _attrs_define

from ..models.field_spec_shadow import FieldSpecShadow
from ..models.field_spec_type import FieldSpecType
from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.field_spec_verb_values import FieldSpecVerbValues


T = TypeVar("T", bound="FieldSpec")


@_attrs_define
class FieldSpec:
    """One column of a stream: where its value comes from and how it is stored.

    ``sources`` are tried in order and the first present value wins:
    ``metric:<Sparkplug metric name>``, ``json:<dotted.path>`` or
    ``ctx:<token>`` (``group``, ``node``, ``device``, ``verb``, ``topic``,
    ``event_type``, ``event_id`` and any top-level scalar of a JSON payload).

        Attributes:
            column (str):
            sources (list[str]):
            shadow (FieldSpecShadow | Unset):  Default: FieldSpecShadow.LATEST.
            type_ (FieldSpecType | Unset):  Default: FieldSpecType.STRING.
            verb_values (FieldSpecVerbValues | Unset):
    """

    column: str
    sources: list[str]
    shadow: FieldSpecShadow | Unset = FieldSpecShadow.LATEST
    type_: FieldSpecType | Unset = FieldSpecType.STRING
    verb_values: FieldSpecVerbValues | Unset = UNSET

    def to_dict(self) -> dict[str, Any]:
        column = self.column

        sources = self.sources

        shadow: str | Unset = UNSET
        if not isinstance(self.shadow, Unset):
            shadow = self.shadow.value

        type_: str | Unset = UNSET
        if not isinstance(self.type_, Unset):
            type_ = self.type_.value

        verb_values: dict[str, Any] | Unset = UNSET
        if not isinstance(self.verb_values, Unset):
            verb_values = self.verb_values.to_dict()

        field_dict: dict[str, Any] = {}

        field_dict.update(
            {
                "column": column,
                "sources": sources,
            }
        )
        if shadow is not UNSET:
            field_dict["shadow"] = shadow
        if type_ is not UNSET:
            field_dict["type"] = type_
        if verb_values is not UNSET:
            field_dict["verb_values"] = verb_values

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.field_spec_verb_values import FieldSpecVerbValues  # noqa: PLC0415

        d = dict(src_dict)
        column = d.pop("column")

        sources = cast(list[str], d.pop("sources"))

        _shadow = d.pop("shadow", UNSET)
        shadow: FieldSpecShadow | Unset
        if isinstance(_shadow, Unset):
            shadow = UNSET
        else:
            shadow = FieldSpecShadow(_shadow)

        _type_ = d.pop("type", UNSET)
        type_: FieldSpecType | Unset
        if isinstance(_type_, Unset):
            type_ = UNSET
        else:
            type_ = FieldSpecType(_type_)

        _verb_values = d.pop("verb_values", UNSET)
        verb_values: FieldSpecVerbValues | Unset
        if isinstance(_verb_values, Unset):
            verb_values = UNSET
        else:
            verb_values = FieldSpecVerbValues.from_dict(_verb_values)

        field_spec = cls(
            column=column,
            sources=sources,
            shadow=shadow,
            type_=type_,
            verb_values=verb_values,
        )

        return field_spec
