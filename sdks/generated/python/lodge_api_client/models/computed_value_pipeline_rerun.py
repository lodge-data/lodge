from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Literal, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define

T = TypeVar("T", bound="ComputedValuePipelineRerun")


@_attrs_define
class ComputedValuePipelineRerun:
    """Start a run of this pipeline to produce the value again.

    Attributes:
        definition_id (UUID):
        kind (Literal['pipeline_run']):
        node_key (None | str):
    """

    definition_id: UUID
    kind: Literal["pipeline_run"]
    node_key: None | str

    def to_dict(self) -> dict[str, Any]:
        definition_id = str(self.definition_id)

        kind = self.kind

        node_key: None | str
        node_key = self.node_key

        field_dict: dict[str, Any] = {}

        field_dict.update(
            {
                "definition_id": definition_id,
                "kind": kind,
                "node_key": node_key,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        definition_id = UUID(d.pop("definition_id"))

        kind = cast(Literal["pipeline_run"], d.pop("kind"))
        if kind != "pipeline_run":
            raise ValueError(f"kind must match const 'pipeline_run', got '{kind}'")

        def _parse_node_key(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        node_key = _parse_node_key(d.pop("node_key"))

        computed_value_pipeline_rerun = cls(
            definition_id=definition_id,
            kind=kind,
            node_key=node_key,
        )

        return computed_value_pipeline_rerun
