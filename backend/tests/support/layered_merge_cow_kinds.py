"""A branch that edits one Main row of every non-graph kind by copy-on-write.

``build_cow_kinds_fixture`` writes a project with one Main row per kind the
merge promotes per change (``branch_resource_integrity.NAMED_MODELS`` less
entities and relationships), then a branch that forks each through the
generic ``ensure_working_copy`` (or the kind's own fork: ``require_branch_owned_table``
for a datatable, ``ensure_branch_owned`` for an automation graph), edits it and
commits everything. The datatable carries data rows, a second table branch
pointer and a checkout; the automation's working copy gains a node that runs a
function the branch created.

Every row the fixture creates is named in ``labels``; the working copies are
named ``<kind>@working_copy``.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timezone
from typing import Any

import pandas as pd
from sqlmodel import Session, select

from backend.core.connectors.security.crypto import encrypt_credentials
from backend.core.ontology.branch_fingerprint import scoped_object_fingerprint
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.core.tables.ingestion.core import create_table_from_dataframe
from backend.models.automation import Function, WorkflowAgentTask
from backend.models.connectors.configs import ConnectorConfig
from backend.models.documents.documents import Document
from backend.models.documents.reports import Report
from backend.models.documents.workspaces import DocumentWorkspace
from backend.models.file_asset import FileAsset
from backend.models.knowledge.entities import OntologySchema
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.glossary_terms import GlossaryTerm
from backend.models.knowledge.ontology_operations import OntologyOperationTypeDefinition
from backend.models.knowledge.operational_rules import OperationalRule
from backend.models.knowledge.relationship_type_definitions import RelationshipTypeDefinition
from backend.models.knowledge.site_models import SiteModelVersion
from backend.models.modeling.lifecycle import ModelAsset
from backend.models.pipelines.definitions import ManagedPipelineDefinition, ManagedPipelineNode
from backend.models.project_branches import ProjectBranch, ProjectBranchChange
from backend.models.projects.projects import Project
from backend.models.publishing import PublishedDataset
from backend.models.tables.branches import DataTableBranch
from backend.models.tables.checkouts import DataTableCheckout
from backend.models.tables.data_tables import DataTable
from backend.models.tables.spreadsheets import SpreadsheetWorkspace
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.models.transforms.storage import Transform
from backend.models.video import VideoAsset, VideoWorkspace
from backend.models.web_corpus import WebCorpus
from backend.models.workspaces.app import AppWorkspace
from backend.models.workspaces.network import NetworkWorkspace
from backend.models.workspaces.network_graph_projections import NetworkGraphProjection
from backend.models.workspaces.network_mappings import NetworkMapping
from backend.models.workspaces.ontology import OntologyWorkspace
from backend.modules.assets import AssetKind
from backend.modules.managed_pipelines.definitions.branching import ensure_branch_owned
from backend.modules.project_branches.copy_on_write import (
    ensure_working_copy,
    record_working_copy_change,
)
from backend.modules.provenance.mutation_gateway import record_asset_state_write
from backend.tests.support.layered_merge_fixture import (
    _commit_everything,
    _label_working_copies,
)
from backend.tests.support.layered_merge_rows import LayeredMergeFixture, entity_row

MAIN_ROWS = pd.DataFrame({"team": ["a", "b"], "height": [70, 72]})
BRANCH_ROWS = pd.DataFrame(
    {"team": ["a", "b", "c"], "height": [71, 72, 75], "weight": [180, 190, 200]}
)

#: kind -> (column the branch edits, the value it writes).
EDITS: dict[str, tuple[str, Any]] = {
    "agent_task": ("description", "branch"),
    "app_workspace": ("description", "branch"),
    "connector": ("display_name", "Branch connector"),
    "document": ("title", "Branch document"),
    "document_workspace": ("description", "branch"),
    "entity_type": ("description", "branch"),
    "file": ("preview_text", "branch"),
    "function": ("description", "branch"),
    "glossary_term": ("definition", "branch"),
    "model": ("description", "branch"),
    "network_graph_projection": ("node_count", 7),
    "network_mapping": ("node_label_col", "team"),
    "network_workspace": ("description", "branch"),
    "ontology_operation": ("description", "branch"),
    "ontology_schema": ("entity_types", [{"name": "player"}]),
    "ontology_workspace": ("description", "branch"),
    "operational_rule": ("description", "branch"),
    "published_dataset": ("description", "branch"),
    "relationship_type": ("description", "branch"),
    "report": ("body_markdown", "branch"),
    "site_model": ("manifest", {"edited": "branch"}),
    "spreadsheet_workspace": ("description", "branch"),
    "tabular_ontology_mapping": ("mapping_config", {"edited": "branch"}),
    "transform": ("description", "branch"),
    "video": ("name", "Branch video"),
    "video_workspace": ("description", "branch"),
    "web_corpus": ("description", "branch"),
    "workflow_automation": ("description", "branch"),
}
#: Kinds forked through their own entry point rather than the generic one.
OWN_FORK = frozenset({"datatable"})
_GUARDED_EDIT_KINDS = frozenset(
    {
        "app_workspace",
        "document_workspace",
        "network_workspace",
        "ontology_workspace",
        "spreadsheet_workspace",
        "transform",
        "video",
        "video_workspace",
    }
)


def build_cow_kinds_fixture(
    session: Session, project: Project, user_id: Any
) -> tuple[LayeredMergeFixture, dict[str, Any]]:
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Copy-on-write kinds",
        clock_at=datetime.now(timezone.utc),
    )
    fixture = LayeredMergeFixture(project, branch, {project.id: "project", user_id: "user"})
    fixture.labels[project.tenant_id] = "tenant"
    main = _build_main(session, fixture, user_id)
    session.commit()
    fixture.add(session, "branch", branch)
    session.commit()
    # Read on Main: inside the branch the overlay hides a Main row once forked.
    refs = {name: (type(row), row.id) for name, row in main.items()}
    main_table_name = main["datatable"].pg_table_name
    with selected_branch_scope(branch.id):
        _fork_and_edit(session, fixture, main, refs, user_id)
        session.commit()
        _commit_everything(session, branch)
        session.commit()
        main["pg_table_names"] = (main_table_name, main["datatable@working_copy"].pg_table_name)
    _label_working_copies(session, fixture)
    return fixture, main


def _build_main(session: Session, fixture: LayeredMergeFixture, user_id: Any) -> dict[str, Any]:
    project = fixture.project
    scoped = {"tenant_id": project.tenant_id, "project_id": project.id}
    table = create_table_from_dataframe(
        session,
        project_id=project.id,
        display_name="Heights",
        df=MAIN_ROWS,
        source_filename="heights.csv",
    )
    fixture.labels[table.id] = "datatable"
    fixture.labels[table.live_transaction_id] = "datatable_head"
    add = fixture.add
    main: dict[str, Any] = {"datatable": table}
    main["file"] = add(
        session,
        "file",
        FileAsset(
            **scoped,
            name="Plan",
            filename="plan.bin",
            blob_key="fixture/plan.bin",
            extra_metadata={"source": "main"},
        ),
    )
    main["facility"] = add(session, "facility", entity_row(fixture, "facility"))
    main["ontology_operation"] = add(
        session,
        "ontology_operation",
        OntologyOperationTypeDefinition(
            **scoped, name="inspect", display_name="Inspect", target_entity_type="player"
        ),
    )
    main["function"] = add(
        session, "function", Function(**scoped, name="score", source_code="def run(): pass")
    )
    main["video"] = add(
        session,
        "video",
        VideoAsset(**scoped, name="Tape", source_file_id=main["file"].id, content_type="video/mp4"),
    )
    for kind, build in _MAIN_BUILDERS.items():
        main[kind] = add(session, kind, build(scoped, main, user_id))
    session.flush()
    return main


_Builder = Callable[[dict[str, Any], dict[str, Any], Any], Any]
_MAIN_BUILDERS: dict[str, _Builder] = {
    "agent_task": lambda s, m, u: WorkflowAgentTask(**s, name="Triage", goal_prompt="triage"),
    "app_workspace": lambda s, m, u: AppWorkspace(**s, name="App"),
    "connector": lambda s, m, u: ConnectorConfig(
        **s,
        connector_type="http",
        display_name="Connector",
        credentials_encrypted=encrypt_credentials({}),
    ),
    "document": lambda s, m, u: Document(
        **s, title="Document", source_path="doc.txt", extra_metadata={"source": "main"}
    ),
    "document_workspace": lambda s, m, u: DocumentWorkspace(**s, name="Notes"),
    "entity_type": lambda s, m, u: EntityTypeDefinition(**s, name="player", display_name="Player"),
    "glossary_term": lambda s, m, u: GlossaryTerm(**s, term="Height"),
    "model": lambda s, m, u: ModelAsset(
        **s,
        name="Model",
        task_type="regression",
        target_column="height",
        input_schema={},
        output_schema={},
        training_spec={},
        release_policy={},
        created_by=u,
        updated_by=u,
    ),
    "network_graph_projection": lambda s, m, u: NetworkGraphProjection(
        **s, graph_signature="sig", layout_algorithm="force"
    ),
    "network_mapping": lambda s, m, u: NetworkMapping(
        **s,
        display_name="Mapping",
        node_table_id=m["datatable"].id,
        node_id_col="team",
        edge_source_col="team",
        edge_target_col="team",
    ),
    "network_workspace": lambda s, m, u: NetworkWorkspace(
        **s, name="Network", source_type="entities"
    ),
    "ontology_schema": lambda s, m, u: OntologySchema(**s),
    "ontology_workspace": lambda s, m, u: OntologyWorkspace(**s, name="Ontology"),
    "operational_rule": lambda s, m, u: OperationalRule(
        **s,
        name="Rule",
        entity_type="player",
        trigger_kind="schedule",
        operation_type_id=m["ontology_operation"].id,
    ),
    "published_dataset": lambda s, m, u: PublishedDataset(
        **s,
        source_type="datatable",
        source_name_at_publish="Heights",
        published_by=u,
        visibility="org",
        label="Heights v1",
    ),
    "relationship_type": lambda s, m, u: RelationshipTypeDefinition(
        **s,
        name="teammate",
        display_name="Teammate",
        from_entity_type="player",
        to_entity_type="player",
        cardinality="many_to_many",
    ),
    "report": lambda s, m, u: Report(**s, title="Report"),
    "site_model": lambda s, m, u: SiteModelVersion(
        **s,
        facility_entity_id=m["facility"].id,
        source_file_id=m["file"].id,
        name="Plant",
        version=1,
    ),
    "spreadsheet_workspace": lambda s, m, u: SpreadsheetWorkspace(**s, name="Sheet"),
    "tabular_ontology_mapping": lambda s, m, u: TabularOntologyMapping(
        **s,
        datatable_id=m["datatable"].id,
        name="Heights mapping",
        schema_fingerprint="schema",
        mapping_config={},
    ),
    "transform": lambda s, m, u: Transform(**s, display_name="Transform", kind="sql"),
    "video_workspace": lambda s, m, u: VideoWorkspace(**s, name="Review", video_id=m["video"].id),
    "web_corpus": lambda s, m, u: WebCorpus(**s, name="Corpus"),
    "workflow_automation": lambda s, m, u: ManagedPipelineDefinition(**s, name="Nightly"),
}


def _fork_and_edit(
    session: Session,
    fixture: LayeredMergeFixture,
    main: dict[str, Any],
    refs: dict[str, tuple[Any, Any]],
    user_id: Any,
) -> None:
    project, add = fixture.project, fixture.add
    scoped = {"tenant_id": project.tenant_id, "project_id": project.id}
    create_table_from_dataframe(
        session,
        project_id=project.id,
        display_name="Heights",
        df=BRANCH_ROWS,
        source_filename="heights.csv",
        target_datatable_id=refs["datatable"][1],
    )
    for kind, (column, value) in EDITS.items():
        model, row_id = refs[kind]
        row = session.exec(
            select(model)
            .where(model.id == row_id)
            .execution_options(include_all_project_branches=True)
        ).one()
        if kind == "workflow_automation":
            working = ensure_branch_owned(session, row, actor_id=None)
        else:
            working = ensure_working_copy(session, row, resource_kind=kind, display_name=kind)
        if kind in _GUARDED_EDIT_KINDS:
            record_asset_state_write(
                session,
                target_kind=AssetKind(kind),
                target_id=working.id,
                project_id=project.id,
                tenant_id=project.tenant_id,
                actor_id=user_id,
                operation_type="asset.field.update",
                tool_name="layered_merge_fixture",
                unit_key=column,
                locator={},
            )
        setattr(working, column, value)
        session.add(working)
        session.flush()
        if kind in {"entity_type", "relationship_type"}:
            # The type editors record the edited definition, which the merge then checks.
            record_working_copy_change(
                session,
                working,
                resource_kind=kind,
                display_name=kind,
                row_fingerprint=scoped_object_fingerprint(working),
            )
        main[f"{kind}@working_copy"] = working
    function = add(
        session,
        "branch_function",
        Function(**scoped, project_branch_id=fixture.branch.id, name="rank", source_code="x"),
    )
    add(
        session,
        "branch_node",
        ManagedPipelineNode(
            **scoped,
            project_branch_id=fixture.branch.id,
            definition_id=main["workflow_automation@working_copy"].id,
            node_key="rank",
            display_name="Rank",
            node_type="function_run",
            config={"function_id": str(function.id)},
        ),
    )
    session.flush()
    _datatable_children(session, fixture, main, user_id)


def _datatable_children(
    session: Session, fixture: LayeredMergeFixture, main: dict[str, Any], user_id: Any
) -> None:
    """A second table branch pointer and a user's checkout on the working copy."""

    change = session.exec(
        select(ProjectBranchChange)
        .where(ProjectBranchChange.branch_id == fixture.branch.id)
        .where(ProjectBranchChange.resource_kind == "datatable")
        .execution_options(include_all_project_branches=True)
    ).one()
    working = session.get(DataTable, change.resource_id)
    assert working is not None
    main["datatable@working_copy"] = working
    pointer = fixture.add(
        session,
        "table_pointer",
        DataTableBranch(
            tenant_id=working.tenant_id,
            project_branch_id=fixture.branch.id,
            datatable_id=working.id,
            name="experiment",
            head_transaction_id=working.live_transaction_id,
        ),
    )
    fixture.add(
        session,
        "table_checkout",
        DataTableCheckout(
            tenant_id=working.tenant_id,
            project_branch_id=fixture.branch.id,
            datatable_id=working.id,
            user_id=user_id,
            branch_id=pointer.id,
        ),
    )


__all__ = ["BRANCH_ROWS", "EDITS", "MAIN_ROWS", "OWN_FORK", "build_cow_kinds_fixture"]
