import uuid

from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMapping


def source_mapping(
    session: Session,
    project: Project,
    *,
    entity_type: str,
    identity_columns: list[str],
    identity_resolution: dict | None = None,
) -> tuple[DataTable, TabularOntologyMapping]:
    columns = [{"name": column, "type": "TEXT"} for column in identity_columns]
    table = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name=f"{entity_type} source",
        pg_table_name=f"dt_{uuid.uuid4().hex}",
        columns=columns,
        row_count=0,
        source_filename=f"{entity_type}.csv",
    )
    config = {
        "entity_type": entity_type,
        "identity_columns": identity_columns,
        "name_column": None,
        "property_mappings": [],
        "relationship_mappings": [],
        "aggregation": "row_per_entity",
    }
    if identity_resolution is not None:
        config["identity_resolution"] = identity_resolution
    mapping = TabularOntologyMapping(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        version=1,
        status="active",
        name=f"{entity_type} mapping",
        schema_fingerprint="test-schema",
        mapping_config=config,
    )
    session.add_all([table, mapping])
    session.commit()
    session.refresh(table)
    session.refresh(mapping)
    return table, mapping


def source_entity(
    project: Project,
    *,
    table_id: uuid.UUID,
    name: str,
    identity: dict[str, str],
    entity_type: str = "regulatory_submission",
    properties: dict[str, str] | None = None,
) -> Entity:
    return Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type=entity_type,
        canonical_name=name,
        aliases=[],
        properties={"_tabular": {"identity": identity}, **(properties or {})},
        mention_count=1,
        source_asset_kind="datatable",
        source_asset_id=table_id,
    )
