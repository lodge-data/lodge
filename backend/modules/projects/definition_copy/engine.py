"""Copy a project's definition into another project, never its data.

``copy_project_definition`` copies entity and relationship types, functions,
agent tasks, tables (schema only, no rows), tabular mappings, pipelines with
their triggers, operation types and apps through their normal services, in
the caller's transaction. Every copied pipeline is created paused
(``triggers_enabled=False``) and gets a copy marker: a skipped run record
whose steps carry the copied output tables, so a function step's first run
writes into the copied table. The markers also make a copy detectable, so a
retried copy finishes instead of copying twice.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Hashable
from typing import Any

import pandas as pd
from sqlmodel import Session

from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.core.tables.ingestion.column_schema import is_internal_column
from backend.core.tables.ingestion.core import create_table_from_dataframe
from backend.core.tables.producers import UPLOAD_PRODUCER_KIND
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.modules.ontology.tabular_mapping import create_manual_tabular_mapping
from backend.modules.projects.definition_copy.creators import (
    create_agent_task_from,
    create_app_from,
    create_entity_type,
    create_function_from,
    create_operation_type_from,
    create_pipeline_from,
    create_relationship_type_from,
)
from backend.modules.projects.definition_copy.errors import DefinitionCopyError
from backend.modules.projects.definition_copy.ids import (
    IdMap,
    forget_history_references,
    refuse_foreign_references,
    uuids_in_value,
)
from backend.modules.projects.definition_copy.markers import (
    holds_definitions,
    record_copy_marker,
    report_from_markers,
)
from backend.modules.projects.definition_copy.models import copy_models
from backend.modules.projects.definition_copy.outputs import bind_function_outputs, output_bindings
from backend.modules.projects.definition_copy.report import CopyReport, pipeline_uses_customer_ai
from backend.modules.projects.definition_copy.table_rows import template_table_rows
from backend.modules.projects.definition_copy.template import (
    EMPTY_COLUMN_DTYPES,
    SELF_DESCRIBING_CONNECTOR_TYPES,
    Asset,
    read_template,
)
from backend.modules.projects.definition_copy.transforms import copy_transforms


def copy_project_definition(
    session: Session,
    *,
    source_project_id: uuid.UUID,
    target_project: Project,
    actor_id: uuid.UUID | None,
    with_data: bool = False,
) -> CopyReport:
    """Copy a template project's definition into ``target_project``. Does not commit.

    Reads only main-branch, non-archived definitions. Creates every asset
    through its normal service. Refuses (``DefinitionCopyError``) before writing
    anything when copied content names an id outside the template.

    ``with_data`` also copies what a person put into the template (see
    ``backend.modules.projects.data_copy``): uploaded files, documents and
    table rows, hand-asserted records and links with their dated values and
    citations, map overlays and folders. Their copies get their ids before
    any definition is read for references, so a definition that names the
    template's file, document or record names its copy.

    A target that already holds a copy (it has copy markers) is not copied
    again: the report is rebuilt from its markers, so ``pipeline_ids`` and
    ``ai_pipeline_ids`` match the first copy and ``created`` is empty. Any
    other target that already has definitions is refused, so a copy never
    merges into existing work or repeats a template that has no pipelines.
    """
    with tenant_scope(None):
        source = session.get(Project, source_project_id)
    if source is None:
        raise DefinitionCopyError("The use case template project does not exist.")
    if source.id == target_project.id:
        raise DefinitionCopyError("A project cannot be copied into itself.")
    with tenant_scope(target_project.tenant_id), selected_branch_scope(None):
        # Every copied pipeline left a marker, so a non-empty report is a done copy.
        earlier = report_from_markers(session, target_project)
        if earlier.pipeline_ids:
            return earlier
        if holds_definitions(session, target_project.id):
            raise DefinitionCopyError(
                "A use case is copied only into a new, empty project. This project "
                "already has definitions of its own."
            )
    template = read_template(session, source, freeze_connector_tables=with_data)
    with tenant_scope(source.tenant_id), selected_branch_scope(None):
        bind_function_outputs(session, template, freeze_unbound=with_data)
    ids = IdMap(template, target_project.id)
    # Deferred: the data copy builds on this package's IdMap and CopyReport.
    from backend.modules.projects.data_copy.engine import copy_template_data, prepare_data_copy

    data = prepare_data_copy(session, source=source, ids=ids) if with_data else None
    forget_history_references(template, ids)
    refuse_foreign_references(session, template, ids)
    # Pipelines, transforms and models get their ids first: tables name the
    # step or transform that writes them, a transform names the table it
    # writes, and a version names its model.
    ids.reserve(
        asset.source_id
        for asset in [
            *template.pipelines,
            *template.transforms,
            *template.models,
            *template.model_versions,
        ]
    )

    report = CopyReport()
    with tenant_scope(target_project.tenant_id), selected_branch_scope(None):
        _copy_entity_types(session, template, ids, target_project, actor_id, report)
        _copy_relationship_types(session, template, ids, target_project, actor_id, report)
        _copy_functions(session, template, ids, target_project, actor_id, report)
        _copy_agent_tasks(session, template, ids, target_project, actor_id, report)
        _copy_tables(session, template, ids, target_project, report, source if with_data else None)
        copy_transforms(session, template, ids, target_project, actor_id, report)
        copy_models(
            session,
            template=template,
            ids=ids,
            source=source,
            target=target_project,
            actor_id=actor_id,
            report=report,
        )
        _copy_mappings(session, template, ids, target_project, actor_id, report)
        _copy_pipelines(session, template, ids, target_project, actor_id, report)
        _copy_operation_types(session, template, ids, target_project, actor_id, report)
        _copy_apps(session, template, ids, target_project, actor_id, report)
        if data is not None:
            copy_template_data(
                session,
                data=data,
                ids=ids,
                source=source,
                target=target_project,
                actor_id=actor_id,
                report=report,
            )
        session.flush()
    report.id_map = dict(ids.created)
    return report


def _count(report: CopyReport, kind: str) -> None:
    report.count(kind)


def _copy_entity_types(session, template, ids, project, actor_id, report) -> None:
    for asset in _parents_first(template.entity_types):
        payload = ids.remap(asset.payload, where=f"Entity type {asset.label!r}")
        row = create_entity_type(session, payload, project, actor_id)
        ids.add(asset.source_id, row.id)
        _count(report, "entity_types")


def _parents_first(types: list[Asset]) -> list[Asset]:
    by_name = {asset.payload["name"]: asset for asset in types}
    return _dependency_order(
        types,
        key=lambda asset: asset.payload["name"],
        dependencies=lambda asset: [
            by_name[parent]
            for parent in [asset.payload.get("parent_type") or ""]
            if parent in by_name
        ],
        cycle_error=lambda asset: (
            f"Entity type {asset.payload['name']!r} is its own ancestor in the template."
        ),
    )


def _copy_relationship_types(session, template, ids, project, actor_id, report) -> None:
    for asset in template.relationship_types:
        payload = ids.remap(asset.payload, where=f"Relationship type {asset.label!r}")
        row = create_relationship_type_from(session, payload, project, actor_id)
        ids.add(asset.source_id, row.id)
        _count(report, "relationship_types")


def _copy_functions(session, template, ids, project, actor_id, report) -> None:
    for asset in template.functions:
        payload = ids.remap(asset.payload, where=f"Function {asset.label!r}")
        function = create_function_from(
            session,
            payload,
            project,
            actor_id,
            authored_by="use_case_template",
            package_reason="Requested by a starting use case",
        )
        ids.add(asset.source_id, function.id)
        _count(report, "functions")


def _copy_agent_tasks(session, template, ids, project, actor_id, report) -> None:
    for asset in template.agent_tasks:
        payload = ids.remap(asset.payload, where=f"Agent task {asset.label!r}")
        task = create_agent_task_from(session, payload, project, actor_id)
        ids.add(asset.source_id, task.id)
        _count(report, "agent_tasks")


def _copy_tables(session, template, ids, project, report, data_source=None) -> None:
    """Create each table; with ``data_source``, an uploaded table keeps its rows.

    With ``data_source``, a frozen table (``frozen_from``: a connector filled
    it, or a pipeline step no longer in the template wrote it) keeps the rows
    last written, as fixed data: nothing in the copy refreshes them.
    A table a copied pipeline writes starts empty either way: the pipeline's
    first run fills it.
    """
    for asset in template.tables:
        payload = ids.remap(asset.payload, where=f"Table {asset.label!r}")
        columns = payload["columns"]
        producer = payload["producer"]
        frozen_from = payload["frozen_from"]
        context: dict[str, Any] = {"source": "self_serve_use_case"}
        if frozen_from is not None:
            context["frozen_from"] = frozen_from
        if (
            data_source is not None
            and payload["producer_kind"] in (None, UPLOAD_PRODUCER_KIND)
            and (frozen_from or {}).get("connector_type") not in SELF_DESCRIBING_CONNECTOR_TYPES
        ):
            frame = template_table_rows(
                session,
                source=data_source,
                table_id=asset.source_id,
                columns=[column["name"] for column in columns],
            )
        else:
            frame = pd.DataFrame(
                {
                    column["name"]: pd.Series([], dtype=EMPTY_COLUMN_DTYPES[column["type"]])
                    for column in columns
                }
            )
        table = create_table_from_dataframe(
            session,
            project.id,
            display_name=payload["display_name"],
            df=frame,
            source_filename=payload["source_filename"] or "",
            materialization_context=context,
            producer_kind=payload["producer_kind"],
            producer_ref=(
                f"{producer['definition_id']}:{producer['node_key']}" if producer else None
            ),
            transactional=True,
        )
        # The template's declared types win, so the copied mapping's schema
        # fingerprint matches what the copied pipeline later writes.
        internal = [column for column in table.columns or [] if is_internal_column(column["name"])]
        table.columns = [*columns, *internal]
        table.pk_columns = payload["pk_columns"]
        table.expected_schema = payload["expected_schema"]
        table.schema_overrides = payload["schema_overrides"]
        session.add(table)
        session.flush()
        ids.add(asset.source_id, table.id)
        _count(report, "tables")
        if frozen_from is not None:
            _count(report, "frozen_tables")


def _copy_mappings(session, template, ids, project, actor_id, report) -> None:
    for asset in _targets_first(template.mappings):
        payload = ids.remap(asset.payload, where=f"Mapping {asset.label!r}")
        table = session.get(DataTable, uuid.UUID(payload["datatable_id"]))
        mapping = create_manual_tabular_mapping(
            session,
            datatable=table,
            project_id=project.id,
            tenant_id=project.tenant_id,
            actor_id=actor_id,
            mapping_config=payload["mapping_config"],
            title=payload["name"],
            proposed_by="use case template",
        )
        ids.add(asset.source_id, mapping.id)
        _count(report, "mappings")


def _targets_first(mappings: list[Asset]) -> list[Asset]:
    """Order mappings so a relationship's target mapping exists before its source."""
    by_id = {asset.source_id: asset for asset in mappings}
    return _dependency_order(
        mappings,
        key=lambda asset: asset.source_id,
        dependencies=lambda asset: [
            by_id[target_id]
            for target_id in sorted(
                uuids_in_value(asset.payload["mapping_config"]) & set(by_id) - {asset.source_id},
                key=str,
            )
        ],
        cycle_error=lambda asset: f"Mappings refer to each other in a cycle at {asset.label!r}.",
    )


def _dependency_order(
    assets: list[Asset],
    *,
    key: Callable[[Asset], Hashable],
    dependencies: Callable[[Asset], list[Asset]],
    cycle_error: Callable[[Asset], str],
) -> list[Asset]:
    """Depth-first order that places every asset after the assets it depends on."""
    ordered: list[Asset] = []
    placed: set[Hashable] = set()

    def place(asset: Asset, trail: tuple[Hashable, ...]) -> None:
        name = key(asset)
        if name in placed:
            return
        if name in trail:
            raise DefinitionCopyError(cycle_error(asset))
        for dependency in dependencies(asset):
            place(dependency, (*trail, name))
        placed.add(name)
        ordered.append(asset)

    for asset in assets:
        place(asset, ())
    return ordered


def _copy_pipelines(session, template, ids, project, actor_id, report) -> None:
    bindings = output_bindings(template, ids)
    for asset in template.pipelines:
        payload = ids.remap(asset.payload, where=f"Pipeline {asset.label!r}")
        # Schedules start paused; the customer turns them on.
        definition = create_pipeline_from(
            session, payload, project, actor_id, row_id=ids.created[asset.source_id]
        )
        record_copy_marker(
            session,
            definition=definition,
            actor_id=actor_id,
            output_bindings=bindings.get(definition.id, {}),
        )
        report.pipeline_ids.append(definition.id)
        if pipeline_uses_customer_ai(
            (node["node_type"], node["config"]) for node in payload["nodes"]
        ):
            report.ai_pipeline_ids.append(definition.id)
        _count(report, "pipelines")


def _copy_operation_types(session, template, ids, project, actor_id, report) -> None:
    for asset in template.operation_types:
        payload = ids.remap(asset.payload, where=f"Operation type {asset.label!r}")
        row = create_operation_type_from(session, payload, project, actor_id)
        ids.add(asset.source_id, row.id)
        _count(report, "operation_types")


def _copy_apps(session, template, ids, project, actor_id, report) -> None:
    for asset in template.apps:
        payload = ids.remap(asset.payload, where=f"App {asset.label!r}")
        workspace = create_app_from(session, payload, project, actor_id)
        ids.add(asset.source_id, workspace.id)
        _count(report, "apps")
