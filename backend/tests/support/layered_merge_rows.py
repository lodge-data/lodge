"""Row builders shared by the layered-merge fixture modules."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from sqlmodel import Session, SQLModel

from backend.models.assets.edges import AssetEdge
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.ontology_property_values import OntologyPropertyValue
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable

FINGERPRINT = "f" * 64
OLD_FINGERPRINT = "e" * 64


@dataclass
class LayeredMergeFixture:
    project: Project
    branch: ProjectBranch
    labels: dict[Any, str] = field(default_factory=dict)

    def add(self, session: Session, name: str, row: Any) -> Any:
        session.add(row)
        session.flush()
        self.labels[row.id] = name
        return row


#: label -> (table, the column that names its target, the Main row it must name):
#: the source facts the fixture writes on committed working copies.
WORKING_COPY_SOURCE_FACTS = {
    "edit_tabular_row": ("entity_tabular_contributions", "entity_id", "edit"),
    "edit_timeseries_ref": ("entity_timeseries_property_refs", "entity_id", "edit"),
    "edit_observation": ("entity_timeseries_observations", "entity_id", "edit"),
    "partner_contribution": (
        "ontology_relationship_contributions",
        "relationship_id",
        "main_partner",
    ),
    "partner_tabular_row": ("entity_tabular_contributions", "relationship_id", "main_partner"),
    "partner_assertion": ("tabular_relationship_assertions", "relationship_id", "main_partner"),
}


def row_label_key(table: str) -> str:
    """The primary-key column that names a row of ``table`` in labelled state."""

    columns = SQLModel.metadata.tables[table].primary_key.columns
    return next(column.name for column in columns if column.name != "branch_scope_id")


def entity_row(fixture: LayeredMergeFixture, name: str, **values: Any) -> Entity:
    return Entity(
        tenant_id=fixture.project.tenant_id,
        project_id=fixture.project.id,
        entity_type="player",
        canonical_name=name,
        aliases=[],
        properties=values.pop("properties", {}),
        source_locator={"url": f"https://example.test/{name}"},
        **values,
    )


def relationship_row(
    fixture: LayeredMergeFixture,
    source: Entity,
    target: Entity,
    relationship_type: str,
    **values: Any,
) -> EntityRelationship:
    return EntityRelationship(
        tenant_id=fixture.project.tenant_id,
        project_id=fixture.project.id,
        from_entity_id=source.id,
        to_entity_id=target.id,
        relationship_type=relationship_type,
        properties={},
        source_locator={"url": f"https://example.test/{relationship_type}"},
        **values,
    )


def value_row(
    fixture: LayeredMergeFixture,
    name: str,
    text: str,
    *,
    entity: Entity | None = None,
    relationship: EntityRelationship | None = None,
    **values: Any,
) -> OntologyPropertyValue:
    return OntologyPropertyValue(
        tenant_id=fixture.project.tenant_id,
        project_id=fixture.project.id,
        target_kind="entity" if entity is not None else "relationship",
        entity_id=entity.id if entity is not None else None,
        relationship_id=relationship.id if relationship is not None else None,
        property_name=name,
        raw_text=text,
        value_text=text,
        **values,
    )


def edge_row(fixture: LayeredMergeFixture, source: DataTable, entity: Entity) -> AssetEdge:
    return AssetEdge(
        tenant_id=fixture.project.tenant_id,
        project_branch_id=fixture.branch.id,
        upstream_kind="datatable",
        upstream_id=source.id,
        downstream_kind="entity",
        downstream_id=entity.id,
        edge_type="produces",
    )


__all__ = [
    "FINGERPRINT",
    "OLD_FINGERPRINT",
    "WORKING_COPY_SOURCE_FACTS",
    "LayeredMergeFixture",
    "edge_row",
    "entity_row",
    "relationship_row",
    "row_label_key",
    "value_row",
]
