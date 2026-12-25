"""Pipeline runs place outputs in the pipeline's output folder, including on a branch."""

import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.middleware.library_context import (
    get_library_destination,
    get_library_folder,
    library_folder_scope,
)
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.documents.documents import Document
from backend.models.pipelines.definitions import ManagedPipelineDefinition, ManagedPipelineNode
from backend.models.pipelines.runs import ManagedPipelineRun, ManagedPipelineRunNode
from backend.models.project_branches import ProjectBranch
from backend.modules.library import operations as library
from backend.modules.library.destinations import (
    StepPlacement,
    beside_pipeline,
    pipeline_destination,
    pipeline_output_folder,
    step_destination,
    step_output_folder,
    step_placements,
)
from backend.modules.managed_pipelines import agent_task_runtime
from backend.modules.managed_pipelines.definitions.branching import ensure_branch_owned
from backend.tests.support.data_access import access_fixture as access_fixture  # noqa: F401

pytestmark = pytest.mark.integration


def _pipeline(session: Session, f, folder: uuid.UUID, name: str) -> ManagedPipelineDefinition:
    with library_folder_scope(folder):
        definition = ManagedPipelineDefinition(
            tenant_id=f.tenant,
            project_id=f.project,
            name=name,
            workspace_kind="workflow_automation",
        )
        session.add(definition)
        session.commit()
    return definition


def test_runs_use_the_chosen_folder_and_fall_back_beside_the_pipeline(owner_engine, access_fixture):
    f = access_fixture
    with tenant_scope(f.tenant), Session(owner_engine) as session:
        root = library.project_root(session, f.project)
        source = library.create_folder(session, f.project, root, "Source data")
        reports = library.create_folder(session, f.project, root, "Reports")
        definition = _pipeline(session, f, source, "Weekly rollup")
        assert pipeline_output_folder(session, f.project, definition.id) == source

        definition.output_folder_id = reports
        session.add(definition)
        session.commit()
        with pipeline_destination(session, f.project, definition.id):
            assert get_library_folder() == reports
            assert get_library_destination() == "shared"

        library.trash_items(session, f.project, [library.ItemRef("folder", reports)])
        session.commit()
        assert pipeline_output_folder(session, f.project, definition.id) == source


def test_a_branch_working_copy_uses_the_folder_holding_its_main_pipeline(
    owner_engine, access_fixture
):
    f = access_fixture
    with tenant_scope(f.tenant), Session(owner_engine) as session:
        root = library.project_root(session, f.project)
        source = library.create_folder(session, f.project, root, "Source data")
        asana = library.create_folder(session, f.project, root, "Asana")
        main = _pipeline(session, f, source, "Weekly rollup")
        _step(session, f, main, "sync", asana)
        branch = ProjectBranch(
            tenant_id=f.tenant,
            project_id=f.project,
            name=f"Rework {uuid.uuid4().hex[:6]}",
            clock_at=datetime.now(timezone.utc),
        )
        session.add(branch)
        session.commit()
        with selected_branch_scope(branch.id):
            main_id = main.id
            copy_id = ensure_branch_owned(session, main, actor_id=None).id
            session.commit()
            assert copy_id != main_id
            assert pipeline_output_folder(session, f.project, copy_id) == source
            assert step_output_folder(session, f.project, copy_id, "sync") == asana
            assert set(step_placements(session, f.project, copy_id)) == {"sync"}


def test_a_pipelines_own_parts_land_beside_it_unless_the_request_names_a_folder(
    owner_engine, access_fixture
):
    f = access_fixture
    with tenant_scope(f.tenant), Session(owner_engine) as session:
        root = library.project_root(session, f.project)
        source = library.create_folder(session, f.project, root, "Source data")
        reports = library.create_folder(session, f.project, root, "Reports")
        definition = _pipeline(session, f, source, "Weekly rollup")
        definition.output_folder_id = reports
        session.add(definition)
        session.commit()
        with beside_pipeline(session, f.project, definition.id):
            assert get_library_folder() == source
            assert get_library_destination() == "shared"
        with library_folder_scope(root), beside_pipeline(session, f.project, definition.id):
            assert get_library_folder() == root


def _step(
    session: Session,
    f,
    definition: ManagedPipelineDefinition,
    key: str,
    folder=None,
    node_type: str = "transform_run",
):
    config = {"transform_id": str(uuid.uuid4())}
    if folder is not None:
        config["output_folder_id"] = str(folder)
    node = ManagedPipelineNode(
        tenant_id=f.tenant,
        project_id=f.project,
        definition_id=definition.id,
        node_key=key,
        node_type=node_type,
        display_name=key.title(),
        config=config,
    )
    session.add(node)
    session.commit()
    return node


def _document(session: Session, f, title: str) -> uuid.UUID:
    document = Document(
        tenant_id=f.tenant, project_id=f.project, title=title, source_path=str(uuid.uuid4())
    )
    session.add(document)
    session.commit()
    return document.id


def _placed(session: Session, document_id: uuid.UUID) -> uuid.UUID | None:
    return session.execute(
        text(
            "SELECT folder_id FROM asset_folder_placements "
            "WHERE asset_kind='document' AND logical_asset_id=:id"
        ),
        {"id": document_id},
    ).scalar_one()


def test_a_step_folder_places_new_outputs_and_falls_back_to_the_pipeline(
    owner_engine, access_fixture
):
    f = access_fixture
    with tenant_scope(f.tenant), Session(owner_engine) as session:
        root = library.project_root(session, f.project)
        source = library.create_folder(session, f.project, root, "Source data")
        asana = library.create_folder(session, f.project, root, "Asana")
        definition = _pipeline(session, f, source, "Weekly rollup")
        _step(session, f, definition, "sync", asana)
        _step(session, f, definition, "rollup")

        assert step_output_folder(session, f.project, definition.id, "sync") == asana
        assert step_output_folder(session, f.project, definition.id, "rollup") == source
        assert step_output_folder(session, f.project, definition.id, "missing") == source
        with step_destination(session, f.project, definition.id, "sync"):
            assert get_library_destination() == "shared"
            synced = _document(session, f, "Synced tasks")
        with step_destination(session, f.project, definition.id, "rollup"):
            rolled = _document(session, f, "Rollup")
        assert _placed(session, synced) == asana
        assert _placed(session, rolled) == source
        placements = step_placements(session, f.project, definition.id)
        assert placements["sync"] == StepPlacement(asana, asana, "Asana", inherited=False)
        assert placements["rollup"] == StepPlacement(None, source, "Source data", inherited=True)

        library.trash_items(session, f.project, [library.ItemRef("folder", asana)])
        session.commit()
        assert step_output_folder(session, f.project, definition.id, "sync") == source
        assert step_placements(session, f.project, definition.id)["sync"] == StepPlacement(
            asana, source, "Source data", inherited=True
        )


def test_an_agent_step_runs_inside_its_own_folder(owner_engine, access_fixture, monkeypatch):
    f = access_fixture
    seen: list[uuid.UUID | None] = []
    monkeypatch.setattr(
        agent_task_runtime,
        "_execute_dispatched_agent_task_node",
        lambda session, run_node_id: seen.append(get_library_folder()),
    )
    with tenant_scope(f.tenant), Session(owner_engine) as session:
        root = library.project_root(session, f.project)
        source = library.create_folder(session, f.project, root, "Source data")
        drafts = library.create_folder(session, f.project, root, "Agent drafts")
        definition = _pipeline(session, f, source, "Weekly audit")
        _step(session, f, definition, "draft", drafts, node_type="agent_run")
        run = ManagedPipelineRun(
            tenant_id=f.tenant,
            project_id=f.project,
            definition_id=definition.id,
            definition_version=1,
            run_key=str(uuid.uuid4()),
            trigger_reason="manual",
        )
        session.add(run)
        session.flush()
        run_node = ManagedPipelineRunNode(
            tenant_id=f.tenant,
            run_id=run.id,
            definition_id=definition.id,
            project_id=f.project,
            node_key="draft",
            node_type="agent_run",
            status="running",
        )
        session.add(run_node)
        session.commit()
        agent_task_runtime.execute_dispatched_agent_task_node(session, run_node_id=run_node.id)
    assert seen == [drafts]


def test_a_reused_output_stays_where_it_was_created(owner_engine, access_fixture):
    f = access_fixture
    with tenant_scope(f.tenant), Session(owner_engine) as session:
        root = library.project_root(session, f.project)
        source = library.create_folder(session, f.project, root, "Source data")
        first = library.create_folder(session, f.project, root, "First home")
        second = library.create_folder(session, f.project, root, "Second home")
        definition = _pipeline(session, f, source, "Weekly rollup")
        node = _step(session, f, definition, "sync", first)
        with step_destination(session, f.project, definition.id, "sync"):
            synced = _document(session, f, "Synced tasks")

        node.config = {**node.config, "output_folder_id": str(second)}
        session.add(node)
        session.commit()
        with step_destination(session, f.project, definition.id, "sync"):
            assert get_library_folder() == second
            document = session.get(Document, synced)
            document.title = "Synced tasks, refreshed"
            session.add(document)
            session.commit()
        assert _placed(session, synced) == first
