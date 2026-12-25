from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..models.computed_value_producer_kind import ComputedValueProducerKind

T = TypeVar("T", bound="ComputedValueProducer")


@_attrs_define
class ComputedValueProducer:
    """The run that wrote the value.

    Attributes:
        kind (ComputedValueProducerKind):
        node_key (None | str):
        run_id (UUID):
        source_id (UUID):
        source_kind (str):
    """

    kind: ComputedValueProducerKind
    node_key: None | str
    run_id: UUID
    source_id: UUID
    source_kind: str
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        kind = self.kind.value

        node_key: None | str
        node_key = self.node_key

        run_id = str(self.run_id)

        source_id = str(self.source_id)

        source_kind = self.source_kind

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "kind": kind,
                "node_key": node_key,
                "run_id": run_id,
                "source_id": source_id,
                "source_kind": source_kind,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        kind = ComputedValueProducerKind(d.pop("kind"))

        def _parse_node_key(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        node_key = _parse_node_key(d.pop("node_key"))

        run_id = UUID(d.pop("run_id"))

        source_id = UUID(d.pop("source_id"))

        source_kind = d.pop("source_kind")

        computed_value_producer = cls(
            kind=kind,
            node_key=node_key,
            run_id=run_id,
            source_id=source_id,
            source_kind=source_kind,
        )

        computed_value_producer.additional_properties = d
        return computed_value_producer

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
