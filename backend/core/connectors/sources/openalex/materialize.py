"""Materialize normalized OpenAlex batches into tables and network workspaces."""

from __future__ import annotations

from typing import Any

import pandas as pd
from sqlmodel import Session, col, select

from backend.core.connectors.sources.openalex.normalize import OpenAlexBatch
from backend.core.network.mappings.service import create_mapping, update_mapping
from backend.core.tables.ingestion.core import create_table_from_dataframe
from backend.models.assets.provenance_operations import ORIGIN_DETERMINISTIC_SYSTEM
from backend.models.connectors.configs import ConnectorConfig
from backend.models.projects.projects import get_project_tenant_id
from backend.models.tables.data_tables import DataTable
from backend.models.workspaces.network import NetworkWorkspace
from backend.models.workspaces.network_mappings import (
    NetworkFilterSpec,
    NetworkMapping,
    NetworkMappingCreate,
    NetworkMappingUpdate,
)
from backend.modules.assets import AssetKind
from backend.modules.provenance.mutation_gateway import record_asset_state_write

OPENALEX_SOURCE_PREFIX = "openalex://"
OPENALEX_NETWORK_SETTINGS = {"size_by": "works_in_subset", "edge_weight": "weight"}


def materialize_openalex_batch(
    session: Session,
    connector: ConnectorConfig,
    batch: OpenAlexBatch,
) -> dict[str, Any]:
    works = _create_table(session, connector, "Works", list(batch.works.values()), "works")
    authors = _create_table(
        session,
        connector,
        "Authors",
        list(batch.authors.values()),
        "authors",
    )
    institutions = _create_table(
        session,
        connector,
        "Institutions",
        list(batch.institutions.values()),
        "institutions",
    )
    authorships = _create_table(
        session,
        connector,
        "Authorships",
        batch.authorships,
        "authorships",
    )
    edges = _create_table(
        session,
        connector,
        "Coauthorship Edges",
        batch.coauthorship_edges,
        "coauthorship_edges",
    )

    mapping_id = None
    workspace_id = None
    if authors.row_count > 0 and edges.row_count > 0:
        mapping = _upsert_network_mapping(session, connector, authors=authors, edges=edges)
        mapping_id = str(mapping.id)
        workspace = _upsert_network_workspace(session, connector, mapping=mapping)
        workspace_id = str(workspace.id)

    table_ids = {
        "works": str(works.id),
        "authors": str(authors.id),
        "institutions": str(institutions.id),
        "authorships": str(authorships.id),
        "coauthorship_edges": str(edges.id),
    }
    return {
        "openalex": {
            "works_ingested": len(batch.works),
            "tables_created": len(table_ids),
            "table_ids": table_ids,
            "network_mapping_id": mapping_id,
            "network_workspace_id": workspace_id,
        }
    }


def _source_path(connector: ConnectorConfig, key: str) -> str:
    return f"{OPENALEX_SOURCE_PREFIX}{connector.id}/{key}"


def _connector_scoped_name(connector: ConnectorConfig, suffix: str) -> str:
    base = (connector.display_name or "OpenAlex").strip() or "OpenAlex"
    return f"{base} {suffix} ({str(connector.id)[:8]})"


def _network_name(connector: ConnectorConfig) -> str:
    return _connector_scoped_name(connector, "Coauthorship Network")


def _network_description(connector: ConnectorConfig) -> str:
    return f"Author collaboration graph generated from {connector.display_name or 'OpenAlex'}."


def _network_mapping_create(
    connector: ConnectorConfig,
    *,
    authors: DataTable,
    edges: DataTable,
) -> NetworkMappingCreate:
    return NetworkMappingCreate(
        project_id=connector.project_id,
        display_name=_network_name(connector),
        node_table_id=authors.id,
        edge_table_id=edges.id,
        node_id_col="author_id",
        node_label_col="display_name",
        edge_source_col="source_author_id",
        edge_target_col="target_author_id",
        edge_weight_col="weight",
        size_by_col="works_in_subset",
        filters=[
            NetworkFilterSpec(
                col="publication_year",
                type="range",
                display_name="Publication year",
            ),
        ],
    )


def _upsert_network_mapping(
    session: Session,
    connector: ConnectorConfig,
    *,
    authors: DataTable,
    edges: DataTable,
) -> NetworkMapping:
    create_payload = _network_mapping_create(connector, authors=authors, edges=edges)
    existing = session.scalars(
        select(NetworkMapping)
        .where(NetworkMapping.project_id == connector.project_id)
        .where(NetworkMapping.display_name == create_payload.display_name)
        .where(col(NetworkMapping.archived_at).is_(None))
        .order_by(col(NetworkMapping.updated_at).desc(), col(NetworkMapping.id).desc())
    ).first()
    if existing is None:
        return create_mapping(session, create_payload)
    return update_mapping(
        session,
        existing,
        NetworkMappingUpdate(
            display_name=create_payload.display_name,
            node_table_id=create_payload.node_table_id,
            edge_table_id=create_payload.edge_table_id,
            node_id_col=create_payload.node_id_col,
            node_label_col=create_payload.node_label_col,
            edge_source_col=create_payload.edge_source_col,
            edge_target_col=create_payload.edge_target_col,
            edge_weight_col=create_payload.edge_weight_col,
            color_by_col=create_payload.color_by_col,
            size_by_col=create_payload.size_by_col,
            shape_by_col=create_payload.shape_by_col,
            filters=create_payload.filters,
        ),
    )


def _upsert_network_workspace(
    session: Session,
    connector: ConnectorConfig,
    *,
    mapping: NetworkMapping,
) -> NetworkWorkspace:
    workspace = session.scalars(
        select(NetworkWorkspace)
        .where(NetworkWorkspace.project_id == connector.project_id)
        .where(NetworkWorkspace.source_type == "mapping")
        .where(NetworkWorkspace.mapping_id == mapping.id)
        .where(col(NetworkWorkspace.archived_at).is_(None))
        .order_by(col(NetworkWorkspace.updated_at).desc(), col(NetworkWorkspace.id).desc())
    ).first()
    if workspace is None:
        workspace = NetworkWorkspace(
            project_id=connector.project_id,
            tenant_id=get_project_tenant_id(session, connector.project_id),
            name=_network_name(connector),
            description=_network_description(connector),
            source_type="mapping",
            mapping_id=mapping.id,
            settings_json=dict(OPENALEX_NETWORK_SETTINGS),
        )
    else:
        from backend.modules.project_branches.copy_on_write import ensure_working_copy

        workspace = ensure_working_copy(
            session,
            workspace,
            resource_kind=AssetKind.NETWORK_WORKSPACE.value,
            display_name=workspace.name,
        )
        workspace.name = _network_name(connector)
        workspace.description = _network_description(connector)
        record_asset_state_write(
            session,
            target_kind=AssetKind.NETWORK_WORKSPACE,
            target_id=workspace.id,
            project_id=workspace.project_id,
            tenant_id=workspace.tenant_id,
            actor_id=None,
            operation_type="connector_materialization",
            tool_name="openalex.materialize_network_workspace",
            unit_key="asset:whole",
            locator={},
            origin_class=ORIGIN_DETERMINISTIC_SYSTEM,
        )
        workspace.settings_json = dict(OPENALEX_NETWORK_SETTINGS)
    session.add(workspace)
    session.commit()
    session.refresh(workspace)
    return workspace


def _create_table(
    session: Session,
    connector: ConnectorConfig,
    display_suffix: str,
    rows: list[dict[str, Any]],
    key: str,
) -> DataTable:
    df = pd.DataFrame(rows)
    if df.empty:
        df = pd.DataFrame(columns=_empty_columns_for(key))
    return create_table_from_dataframe(
        session,
        connector.project_id,
        _connector_scoped_name(connector, display_suffix),
        df,
        source_filename=f"openalex_{key}.csv",
        connector_config_id=connector.id,
        source_path=_source_path(connector, key),
    )


def _empty_columns_for(key: str) -> list[str]:
    return {
        "works": [
            "work_id",
            "openalex_url",
            "doi",
            "title",
            "abstract",
            "publication_year",
            "publication_date",
            "type",
            "cited_by_count",
            "is_open_access",
            "open_access_status",
            "source_name",
            "primary_topic",
            "topics",
            "authors",
            "institutions",
            "author_count",
            "institution_count",
            "referenced_work_count",
            "updated_date",
        ],
        "authors": [
            "author_id",
            "display_name",
            "orcid",
            "works_count",
            "cited_by_count",
            "works_in_subset",
            "subset_cited_by_count",
        ],
        "institutions": ["institution_id", "display_name", "country_code", "type", "ror"],
        "authorships": [
            "work_id",
            "work_title",
            "author_id",
            "author_name",
            "author_position",
            "institution_id",
            "institution_name",
            "publication_year",
            "is_corresponding",
        ],
        "coauthorship_edges": [
            "source_author_id",
            "target_author_id",
            "source_author_name",
            "target_author_name",
            "work_id",
            "work_title",
            "publication_year",
            "weight",
        ],
    }[key]
