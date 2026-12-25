from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar
from uuid import UUID

from attrs import define as _attrs_define

from ..models.graph_layer import GraphLayer
from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.dependency_rule import DependencyRule


T = TypeVar("T", bound="DependencyRequest")


@_attrs_define
class DependencyRequest:
    """
    Attributes:
        entity_ids (list[UUID]):
        rules (list[DependencyRule]):
        include_type_dependents (bool | Unset): Also list, for each entity type of the requested project that the result
            reaches, the relationship types and mappings of other projects that use it. Default: False.
        layer (GraphLayer | Unset):
        max_edges (int | Unset):  Default: 10000.
        max_hops (int | Unset):  Default: 24.
        max_nodes (int | Unset):  Default: 5000.
        start_state (str | Unset):  Default: 'root'.
    """

    entity_ids: list[UUID]
    rules: list[DependencyRule]
    include_type_dependents: bool | Unset = False
    layer: GraphLayer | Unset = UNSET
    max_edges: int | Unset = 10000
    max_hops: int | Unset = 24
    max_nodes: int | Unset = 5000
    start_state: str | Unset = "root"

    def to_dict(self) -> dict[str, Any]:
        entity_ids = []
        for entity_ids_item_data in self.entity_ids:
            entity_ids_item = str(entity_ids_item_data)
            entity_ids.append(entity_ids_item)

        rules = []
        for rules_item_data in self.rules:
            rules_item = rules_item_data.to_dict()
            rules.append(rules_item)

        include_type_dependents = self.include_type_dependents

        layer: str | Unset = UNSET
        if not isinstance(self.layer, Unset):
            layer = self.layer.value

        max_edges = self.max_edges

        max_hops = self.max_hops

        max_nodes = self.max_nodes

        start_state = self.start_state

        field_dict: dict[str, Any] = {}

        field_dict.update(
            {
                "entity_ids": entity_ids,
                "rules": rules,
            }
        )
        if include_type_dependents is not UNSET:
            field_dict["include_type_dependents"] = include_type_dependents
        if layer is not UNSET:
            field_dict["layer"] = layer
        if max_edges is not UNSET:
            field_dict["max_edges"] = max_edges
        if max_hops is not UNSET:
            field_dict["max_hops"] = max_hops
        if max_nodes is not UNSET:
            field_dict["max_nodes"] = max_nodes
        if start_state is not UNSET:
            field_dict["start_state"] = start_state

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.dependency_rule import DependencyRule  # noqa: PLC0415

        d = dict(src_dict)
        entity_ids = []
        _entity_ids = d.pop("entity_ids")
        for entity_ids_item_data in _entity_ids:
            entity_ids_item = UUID(entity_ids_item_data)

            entity_ids.append(entity_ids_item)

        rules = []
        _rules = d.pop("rules")
        for rules_item_data in _rules:
            rules_item = DependencyRule.from_dict(rules_item_data)

            rules.append(rules_item)

        include_type_dependents = d.pop("include_type_dependents", UNSET)

        _layer = d.pop("layer", UNSET)
        layer: GraphLayer | Unset
        if isinstance(_layer, Unset):
            layer = UNSET
        else:
            layer = GraphLayer(_layer)

        max_edges = d.pop("max_edges", UNSET)

        max_hops = d.pop("max_hops", UNSET)

        max_nodes = d.pop("max_nodes", UNSET)

        start_state = d.pop("start_state", UNSET)

        dependency_request = cls(
            entity_ids=entity_ids,
            rules=rules,
            include_type_dependents=include_type_dependents,
            layer=layer,
            max_edges=max_edges,
            max_hops=max_hops,
            max_nodes=max_nodes,
            start_state=start_state,
        )

        return dependency_request
