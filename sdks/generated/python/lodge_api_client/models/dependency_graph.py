from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.dependency_edge import DependencyEdge
    from ..models.dependency_graph_states import DependencyGraphStates
    from ..models.dependency_node import DependencyNode
    from ..models.type_dependent_read import TypeDependentRead


T = TypeVar("T", bound="DependencyGraph")


@_attrs_define
class DependencyGraph:
    """The readable dependency closure; unreadable nodes and edges are left out.

    Attributes:
        complete (bool):
        edges (list[DependencyEdge]):
        nodes (list[DependencyNode]):
        projection_fresh (bool):
        projection_id (UUID):
        signature (str):
        states (DependencyGraphStates): Entity ids reached in each traversal state, keyed by state name.
        type_dependents (list[TypeDependentRead] | Unset): Set when include_type_dependents is requested: other
            projects' relationship types and mappings that use an entity type of this project in the result.
    """

    complete: bool
    edges: list[DependencyEdge]
    nodes: list[DependencyNode]
    projection_fresh: bool
    projection_id: UUID
    signature: str
    states: DependencyGraphStates
    type_dependents: list[TypeDependentRead] | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        complete = self.complete

        edges = []
        for edges_item_data in self.edges:
            edges_item = edges_item_data.to_dict()
            edges.append(edges_item)

        nodes = []
        for nodes_item_data in self.nodes:
            nodes_item = nodes_item_data.to_dict()
            nodes.append(nodes_item)

        projection_fresh = self.projection_fresh

        projection_id = str(self.projection_id)

        signature = self.signature

        states = self.states.to_dict()

        type_dependents: list[dict[str, Any]] | Unset = UNSET
        if not isinstance(self.type_dependents, Unset):
            type_dependents = []
            for type_dependents_item_data in self.type_dependents:
                type_dependents_item = type_dependents_item_data.to_dict()
                type_dependents.append(type_dependents_item)

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "complete": complete,
                "edges": edges,
                "nodes": nodes,
                "projection_fresh": projection_fresh,
                "projection_id": projection_id,
                "signature": signature,
                "states": states,
            }
        )
        if type_dependents is not UNSET:
            field_dict["type_dependents"] = type_dependents

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.dependency_edge import DependencyEdge  # noqa: PLC0415
        from ..models.dependency_graph_states import DependencyGraphStates  # noqa: PLC0415
        from ..models.dependency_node import DependencyNode  # noqa: PLC0415
        from ..models.type_dependent_read import TypeDependentRead  # noqa: PLC0415

        d = dict(src_dict)
        complete = d.pop("complete")

        edges = []
        _edges = d.pop("edges")
        for edges_item_data in _edges:
            edges_item = DependencyEdge.from_dict(edges_item_data)

            edges.append(edges_item)

        nodes = []
        _nodes = d.pop("nodes")
        for nodes_item_data in _nodes:
            nodes_item = DependencyNode.from_dict(nodes_item_data)

            nodes.append(nodes_item)

        projection_fresh = d.pop("projection_fresh")

        projection_id = UUID(d.pop("projection_id"))

        signature = d.pop("signature")

        states = DependencyGraphStates.from_dict(d.pop("states"))

        _type_dependents = d.pop("type_dependents", UNSET)
        type_dependents: list[TypeDependentRead] | Unset = UNSET
        if _type_dependents is not UNSET:
            type_dependents = []
            for type_dependents_item_data in _type_dependents:
                type_dependents_item = TypeDependentRead.from_dict(type_dependents_item_data)

                type_dependents.append(type_dependents_item)

        dependency_graph = cls(
            complete=complete,
            edges=edges,
            nodes=nodes,
            projection_fresh=projection_fresh,
            projection_id=projection_id,
            signature=signature,
            states=states,
            type_dependents=type_dependents,
        )

        dependency_graph.additional_properties = d
        return dependency_graph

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
