"""Read a template project's definitions as plain data, ready to copy.

Only main-branch, non-archived definitions are read, inside the template's
own tenant. Rows, entities, credentials, secrets, documents, folders and
tenant settings are never read, and a definition copy reads no connectors (an
app template install asks for their configuration, never their credentials).
A table filled by a document, or by a producer a copy cannot reproduce,
refuses the copy.

A table a connector fills refuses a definition-only copy: without the
connector it would stay empty. A copy that keeps the template's data
(``freeze_connector_tables``) copies it instead as a frozen table holding the
rows the connector last wrote, and leaves the connector behind: the steps
that sync or write through a connector and the triggers that wait on one are
dropped from the copied pipelines, and a pipeline left with no steps is not
copied. Connectors and their credentials are never copied either way.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from sqlmodel import Session, col, select

from backend.core.connectors.sources.lodge_project_operations import LodgeProjectOperationsSource
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.core.ontology.branch_visibility import main_owned_clause
from backend.core.tables.ingestion.column_schema import is_internal_column
from backend.core.tables.producers import UPLOAD_PRODUCER_KIND
from backend.models.connectors.configs import ConnectorConfig
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.models.transforms.storage import Transform
from backend.modules.managed_pipelines.function_materialize import (
    PIPELINE_FUNCTION_PRODUCER_KIND,
)
from backend.modules.ontology.tabular_mapping.lineage import current_reference_ids
from backend.modules.projects.definition_copy.errors import DefinitionCopyError
from backend.modules.projects.definition_copy.readers import (
    Asset,
    read_agent_tasks,
    read_apps,
    read_connectors,
    read_entity_types,
    read_functions,
    read_operation_types,
    read_pipelines,
    read_relationship_types,
    read_rules,
)

#: Mapping config keys that record history, not definition. They are stamped
#: again when the copied mapping is approved.
_MAPPING_HISTORY_KEYS = frozenset({"schema_fingerprint", "replaces_mapping_id"})
#: Empty-column dtypes whose detected type equals the template column's type.
EMPTY_COLUMN_DTYPES = {
    "BIGINT": "Int64",
    "DOUBLE PRECISION": "float64",
    "BOOLEAN": "boolean",
    "TIMESTAMP": "datetime64[ns]",
    "TEXT": "object",
    # GEOMETRY is a schema override; its cells are stored as WKT text.
    "GEOMETRY": "object",
}
#: Connectors whose rows describe the template project itself (its own runs
#: and review items), not the outside world. A frozen copy of their table
#: keeps its columns but no rows: in the copy the rows would describe runs the
#: copy never had.
SELF_DESCRIBING_CONNECTOR_TYPES = frozenset({LodgeProjectOperationsSource.connector_type})


@dataclass
class Template:
    project_id: uuid.UUID
    tenant_id: uuid.UUID | None
    entity_types: list[Asset]
    relationship_types: list[Asset]
    functions: list[Asset]
    agent_tasks: list[Asset]
    tables: list[Asset]
    transforms: list[Asset]
    mappings: list[Asset]
    pipelines: list[Asset]
    models: list[Asset]
    #: Only the trained versions a copied pipeline step names.
    model_versions: list[Asset]
    operation_types: list[Asset]
    apps: list[Asset]
    #: Read only by an app template install; a definition copy carries neither.
    rules: list[Asset] = field(default_factory=list)
    connectors: list[Asset] = field(default_factory=list)

    def all_assets(self) -> list[Asset]:
        return [
            *self.entity_types,
            *self.relationship_types,
            *self.functions,
            *self.agent_tasks,
            *self.tables,
            *self.transforms,
            *self.mappings,
            *self.pipelines,
            *self.models,
            *self.model_versions,
            *self.operation_types,
            *self.apps,
            *self.rules,
            *self.connectors,
        ]


#: What a definition copy reads; it never carries rules or connectors.
COPY_KINDS = frozenset(
    {
        "entity_types",
        "relationship_types",
        "functions",
        "agent_tasks",
        "tables",
        "transforms",
        "mappings",
        "pipelines",
        "models",
        "model_versions",
        "operation_types",
        "apps",
    }
)


def read_template(
    session: Session,
    source: Project,
    *,
    freeze_connector_tables: bool = False,
    kinds: frozenset[str] = COPY_KINDS,
    defer_problems: bool = False,
    app_id: uuid.UUID | None = None,
) -> Template:
    """Plain copies of the template's main-branch definitions, read in its own tenant.

    ``kinds`` names the ``Template`` fields to read; every other field is empty.
    ``freeze_connector_tables`` reads a connector's table as a frozen table
    and leaves the template's connector steps and triggers out of its
    pipelines (see the module docstring).
    """

    def read(kind: str, reader: Callable[[], list[Asset]]) -> list[Asset]:
        return reader() if kind in kinds else []

    with tenant_scope(source.tenant_id), selected_branch_scope(None):
        template = Template(
            project_id=source.id,
            tenant_id=source.tenant_id,
            entity_types=read("entity_types", lambda: read_entity_types(session, source.id)),
            relationship_types=read(
                "relationship_types",
                lambda: read_relationship_types(session, source.id, defer_problems=defer_problems),
            ),
            functions=read("functions", lambda: read_functions(session, source.id)),
            agent_tasks=read("agent_tasks", lambda: read_agent_tasks(session, source.id)),
            tables=read(
                "tables", lambda: _read_tables(session, source.id, freeze_connector_tables)
            ),
            transforms=read("transforms", lambda: _read_transforms(session, source.id)),
            mappings=[],
            pipelines=read(
                "pipelines",
                lambda: read_pipelines(
                    session, source.id, freeze_connector_tables, defer_problems=defer_problems
                ),
            ),
            models=[],
            model_versions=[],
            operation_types=read(
                "operation_types", lambda: read_operation_types(session, source.id)
            ),
            apps=read("apps", lambda: read_apps(session, source.id, app_id)),
            rules=read("rules", lambda: read_rules(session, source.id)),
            connectors=read("connectors", lambda: read_connectors(session, source.id)),
        )
        # Deferred: the model reader builds on this module's Asset.
        from backend.modules.projects.definition_copy.models import (
            read_model_versions,
            read_models,
        )

        template.models = read("models", lambda: read_models(session, source.id))
        template.model_versions = read(
            "model_versions",
            lambda: read_model_versions(session, template.pipelines, template.models),
        )
        template.mappings = read(
            "mappings",
            lambda: _read_mappings(session, source, {asset.source_id for asset in template.tables}),
        )
    return template


def _read_tables(
    session: Session, project_id: uuid.UUID, freeze_connector_tables: bool
) -> list[Asset]:
    rows = session.exec(
        select(DataTable)
        .where(DataTable.project_id == project_id)
        .where(main_owned_clause(DataTable.project_branch_id))
        .where(col(DataTable.archived_at).is_(None))
        .order_by(col(DataTable.display_name))
    ).all()
    assets = []
    for row in rows:
        frozen_from: dict[str, str] | None = None
        if row.connector_config_id is not None:
            if not freeze_connector_tables:
                raise DefinitionCopyError(
                    f"Table {row.display_name!r} is filled by a connector, and connectors and "
                    "their credentials are never copied. Remove the connector table from the "
                    "template, or copy the template with its data to freeze the table."
                )
            frozen_from = {"kind": "connector", "connector_type": _connector_type(session, row)}
        if row.document_id is not None:
            raise DefinitionCopyError(
                f"Table {row.display_name!r} comes from a document, and documents are "
                "never copied. Remove it from the template."
            )
        if row.producer_kind not in (None, UPLOAD_PRODUCER_KIND, PIPELINE_FUNCTION_PRODUCER_KIND):
            raise DefinitionCopyError(
                f"Table {row.display_name!r} is written by {row.producer_kind!r}, which a "
                "copy cannot reproduce. Remove it from the template."
            )
        user_columns = [
            column for column in row.columns or [] if not is_internal_column(column["name"])
        ]
        for column in user_columns:
            if column.get("type") not in EMPTY_COLUMN_DTYPES:
                raise DefinitionCopyError(
                    f"Table {row.display_name!r} column {column['name']!r} has type "
                    f"{column.get('type')!r}, which a copy cannot create."
                )
        assets.append(
            Asset(
                "table",
                row.id,
                row.display_name,
                {
                    "display_name": row.display_name,
                    "source_filename": row.source_filename,
                    "columns": user_columns,
                    "pk_columns": row.pk_columns,
                    "expected_schema": row.expected_schema,
                    "schema_overrides": row.schema_overrides,
                    "producer_kind": row.producer_kind,
                    # Filled by outputs.bind_function_outputs for pipeline-written tables.
                    "producer": None,
                    # Why the copy holds the template's rows as fixed data, if it does.
                    "frozen_from": frozen_from,
                },
            )
        )
        assets[-1].payload["_producer_ref"] = row.producer_ref
    return assets


def _read_transforms(session: Session, project_id: uuid.UUID) -> list[Asset]:
    rows = session.exec(
        select(Transform)
        .where(Transform.project_id == project_id)
        .where(main_owned_clause(Transform.project_branch_id))
        .where(col(Transform.archived_at).is_(None))
        .order_by(col(Transform.display_name))
    ).all()
    return [
        Asset(
            "transform",
            row.id,
            row.display_name,
            {
                "display_name": row.display_name,
                "description": row.description,
                "kind": row.kind,
                "operation_kind": row.operation_kind,
                "operation_config": row.operation_config,
                "source_code": row.source_code,
                "inputs": row.inputs,
                # The copied table it writes; a run with none creates a new table.
                "output_asset_kind": row.output_asset_kind,
                "output_asset_id": str(row.output_asset_id) if row.output_asset_id else None,
                # An approved template version is approved in the copy too, so a
                # step that runs only approved code still runs.
                "published": row.published_version_id is not None,
            },
        )
        for row in rows
    ]


def _connector_type(session: Session, table: DataTable) -> str:
    connector = session.get(ConnectorConfig, table.connector_config_id)
    if connector is None:
        raise DefinitionCopyError(
            f"Table {table.display_name!r} names a connector that no longer exists."
        )
    return connector.connector_type


def _read_mappings(session: Session, source: Project, table_ids: set[uuid.UUID]) -> list[Asset]:
    rows = [
        row
        for row in session.exec(
            select(TabularOntologyMapping)
            .where(TabularOntologyMapping.project_id == source.id)
            .where(main_owned_clause(TabularOntologyMapping.project_branch_id))
            .where(TabularOntologyMapping.status == "active")
            .order_by(col(TabularOntologyMapping.name))
        ).all()
        if row.datatable_id in table_ids
    ]
    configs = [
        {
            key: value
            for key, value in (row.mapping_config or {}).items()
            if key not in _MAPPING_HISTORY_KEYS
        }
        for row in rows
    ]
    # A stored target may name a mapping a newer version superseded;
    # materialization follows it to the active one, and so does the copy,
    # which copies only active mappings.
    current = current_reference_ids(
        session,
        [target for config in configs for target in _relationship_targets(config)],
        project_id=source.id,
        tenant_id=source.tenant_id,
    )
    return [
        Asset(
            "mapping",
            row.id,
            row.name,
            {
                "name": row.name,
                "datatable_id": str(row.datatable_id),
                "mapping_config": _retargeted(config, current),
            },
        )
        for row, config in zip(rows, configs)
    ]


def _target_id(item: Any) -> uuid.UUID | None:
    if isinstance(item, dict) and item.get("target_mapping_id"):
        return uuid.UUID(str(item["target_mapping_id"]))
    return None


def _relationship_targets(config: dict[str, Any]) -> list[uuid.UUID]:
    relationships = config.get("relationship_mappings")
    if not isinstance(relationships, list):
        return []
    return [target for item in relationships if (target := _target_id(item)) is not None]


def _retargeted(config: dict[str, Any], current: dict[uuid.UUID, uuid.UUID]) -> dict[str, Any]:
    """``config`` with each relationship's target mapping named by its active version."""
    relationships = config.get("relationship_mappings")
    if not isinstance(relationships, list):
        return config
    retargeted = []
    for item in relationships:
        target = _target_id(item)
        if target is not None and target in current:
            item = {**item, "target_mapping_id": str(current[target])}
        retargeted.append(item)
    return {**config, "relationship_mappings": retargeted}
