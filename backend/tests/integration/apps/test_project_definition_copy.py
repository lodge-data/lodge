"""Copying a template project's definition into another tenant's project.

The template is built through the normal services: entity and relationship
types, two tables that hold rows, two mappings (one names the other), a
function, two pipelines (one scheduled), an operation type and an app whose
source names template ids. The copy must carry every definition, no rows, no
connector or secret, and no id that points back into the template.
"""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session

from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.core.tables.ingestion.column_schema import is_internal_column
from backend.models.automation import Function
from backend.models.knowledge.entity_type_definitions import PROPERTY_TEMPORAL, EntityTypeDefinition
from backend.models.knowledge.relationship_type_definitions import RelationshipTypeDefinition
from backend.models.pipelines import (
    ManagedPipelineDefinition,
)
from backend.models.pipelines.definitions import ManagedPipelineNode, ManagedPipelineTrigger
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.models.workspaces.app import AppWorkspace
from backend.modules.projects.definition_copy import (
    DefinitionCopyError,
    copy_markers,
)
from backend.modules.projects.definition_copy import engine as copy_engine
from backend.tests.support.definition_copy_readback import (
    by_name,
    copied_definition_content,
    copy_into,
    definition_counts,
    project_rows,
    stored_row_count,
    template_ids,
    uuids_anywhere,
)
from backend.tests.support.definition_copy_world import (
    DAILY_CRON,
    EXPECTED_CREATED,
    ONTOLOGY_PIPELINE,
    SCORING_PIPELINE,
    SHIPMENT_ROWS,
    SUPPLIER_ROWS,
    Org,
    TemplateWorld,
    _table,
    build_template,
    make_org,
)
from backend.tests.support.self_serve_signup import (
    configure_self_serve_signup,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("native_scratch_for_small_tests")]


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _storage_metering_inside_the_test_transaction(monkeypatch: pytest.MonkeyPatch) -> None:
    # Storage metering opens its own connection, which cannot see a tenant
    # created inside this savepoint-isolated test; the signup tests' setup
    # routes it around that.
    configure_self_serve_signup(monkeypatch)


@pytest.fixture
def template(db_session: Session) -> TemplateWorld:
    world = build_template(db_session, make_org(db_session, "Template"))
    db_session.commit()
    return world


@pytest.fixture
def target(db_session: Session) -> Org:
    org = make_org(db_session, "Customer")
    db_session.commit()
    return org


# ---------------------------------------------------------------------------
# 1. The whole definition, no rows, no reference back into the template
# ---------------------------------------------------------------------------


def test_copy_creates_every_definition_with_empty_tables_and_no_template_ids(
    db_session: Session, template: TemplateWorld, target: Org
) -> None:
    source_ids = template_ids(db_session, template.org.project)

    report = copy_into(db_session, template, target)
    db_session.commit()

    assert report.created == EXPECTED_CREATED
    counts = definition_counts(db_session, target.project)
    assert {kind: count for kind, count in counts.items() if count} == EXPECTED_CREATED

    with tenant_scope(target.tenant_id), selected_branch_scope(None):
        tables = by_name(project_rows(db_session, DataTable, target.project.id), "display_name")
        mappings = by_name(project_rows(db_session, TabularOntologyMapping, target.project.id))
        pipelines = by_name(project_rows(db_session, ManagedPipelineDefinition, target.project.id))
        [function] = project_rows(db_session, Function, target.project.id)
        types = by_name(project_rows(db_session, EntityTypeDefinition, target.project.id))
        [relationship] = project_rows(db_session, RelationshipTypeDefinition, target.project.id)
        [app] = project_rows(db_session, AppWorkspace, target.project.id)
        nodes = {
            (node.definition_id, node.node_key): node
            for node in project_rows(db_session, ManagedPipelineNode, target.project.id)
        }
        [cron] = [
            trigger
            for trigger in project_rows(db_session, ManagedPipelineTrigger, target.project.id)
            if trigger.trigger_type == "cron"
        ]

    # Schema only: the copies hold no rows, the template keeps its rows.
    assert set(tables) == {"Suppliers", "Shipments"}
    for name, source in (("Suppliers", template.suppliers), ("Shipments", template.shipments)):
        copy = tables[name]
        assert copy.row_count == 0
        assert stored_row_count(db_session, copy) == 0
        assert _user_columns(copy) == _user_columns(source)
        assert copy.connector_config_id is None and copy.document_id is None
    assert stored_row_count(db_session, template.shipments) == len(SHIPMENT_ROWS)
    assert stored_row_count(db_session, template.suppliers) == len(SUPPLIER_ROWS)

    # Every reference was remapped to the copy.
    id_map = report.id_map
    assert id_map[template.org.project.id] == target.project.id
    assert set(id_map.values()) - {target.project.id} <= _target_ids(db_session, target.project)
    assert mappings["Suppliers"].datatable_id == tables["Suppliers"].id
    assert mappings["Shipments"].datatable_id == tables["Shipments"].id
    [relationship_mapping] = mappings["Shipments"].mapping_config["relationship_mappings"]
    assert relationship_mapping["target_mapping_id"] == str(mappings["Suppliers"].id)
    assert types["supplier"].parent_type == "organization"
    assert (relationship.from_entity_type, relationship.to_entity_type) == ("shipment", "supplier")
    assert relationship.from_type_project_id is None
    assert relationship.to_type_project_id is None

    scoring = pipelines[SCORING_PIPELINE]
    score = nodes[(scoring.id, "score")].config
    assert score["function_id"] == str(function.id)
    assert score["static_input_assets"] == [
        {"asset_kind": "datatable", "asset_id": str(tables["Shipments"].id)}
    ]
    assert score["settings"] == {
        "entity_type_id": str(types["shipment"].id),
        "supplier_table_id": str(tables["Suppliers"].id),
    }
    assert nodes[(scoring.id, "refresh")].config["datatable_id"] == str(tables["Shipments"].id)
    ontology = pipelines[ONTOLOGY_PIPELINE]
    assert nodes[(ontology.id, "map")].config["datatable_ids"] == [
        str(tables["Suppliers"].id),
        str(tables["Shipments"].id),
    ]
    assert cron.definition_id == scoring.id
    assert cron.config == DAILY_CRON
    assert app.source_files["src/ids.ts"] == (
        f"export const SHIPMENTS_TABLE = '{tables['Shipments'].id}';\n"
        f"export const SHIPMENT_TYPE = '{types['shipment'].id}';\n"
        f"export const SCORING_PIPELINE = '{scoring.id}';\n"
        f"export const SHIPMENTS_MAPPING = '{mappings['Shipments'].id}';\n"
    )

    # Nothing anywhere in the copied content names a template id.
    target_ids = _target_ids(db_session, target.project)
    for where, value in copied_definition_content(db_session, target.project).items():
        found = uuids_anywhere(value)
        assert not found & source_ids, f"{where} names a template id"
        assert found <= target_ids, f"{where} names an id outside the copied project"

    # The report and the copy markers agree on which pipeline needs the customer's AI.
    assert set(report.pipeline_ids) == {scoring.id, ontology.id}
    assert report.ai_pipeline_ids == [ontology.id]
    assert report.non_ai_pipeline_ids == [scoring.id]
    with tenant_scope(target.tenant_id):
        markers = copy_markers(db_session, target.project.id)
    assert {marker.definition_id for marker in markers} == {scoring.id, ontology.id}
    assert {marker.status for marker in markers} == {"skipped"}


def _user_columns(table: DataTable) -> list[tuple[str, str]]:
    return [
        (column["name"], column["type"])
        for column in table.columns or []
        if not is_internal_column(column["name"])
    ]


def _target_ids(session: Session, project: Project) -> set[uuid.UUID]:
    """Every id the copied project owns, the same way ``template_ids`` reads the template."""
    return template_ids(session, project)


# ---------------------------------------------------------------------------
# 2. Only a new, empty project is copied into
# ---------------------------------------------------------------------------


def test_a_project_with_its_own_definitions_is_never_copied_into(
    db_session: Session, template: TemplateWorld, target: Org
) -> None:
    with tenant_scope(target.tenant_id), selected_branch_scope(None):
        _table(db_session, target.project, "Own work", SUPPLIER_ROWS)
    db_session.commit()

    with pytest.raises(DefinitionCopyError, match="only into a new, empty project"):
        copy_into(db_session, template, target)

    db_session.rollback()
    counts = definition_counts(db_session, target.project)
    assert counts["tables"] == 1
    assert sum(counts.values()) == 1
    with tenant_scope(target.tenant_id):
        assert copy_markers(db_session, target.project.id) == []


# ---------------------------------------------------------------------------
# 3. A retried copy does not copy twice
# ---------------------------------------------------------------------------


def test_copying_twice_into_one_project_returns_the_first_copy(
    db_session: Session, template: TemplateWorld, target: Org
) -> None:
    first = copy_into(db_session, template, target)
    db_session.commit()
    after_first = definition_counts(db_session, target.project)

    second = copy_into(db_session, template, target)
    db_session.commit()

    assert sorted(second.pipeline_ids) == sorted(first.pipeline_ids)
    assert second.ai_pipeline_ids == first.ai_pipeline_ids
    assert second.non_ai_pipeline_ids == first.non_ai_pipeline_ids
    assert second.created == {}
    assert definition_counts(db_session, target.project) == after_first
    with tenant_scope(target.tenant_id):
        markers = copy_markers(db_session, target.project.id)
    assert sorted(marker.definition_id for marker in markers) == sorted(first.pipeline_ids)


# ---------------------------------------------------------------------------
# 4. A copy that fails partway leaves nothing behind
# ---------------------------------------------------------------------------


def _fail_copying_apps(monkeypatch: pytest.MonkeyPatch, seen: dict[str, int]) -> None:
    def fail(session, template, ids, project, actor_id, report) -> None:
        seen.update(report.created)
        raise RuntimeError("app copy failed")

    monkeypatch.setattr(copy_engine, "_copy_apps", fail)


def _fail_second_mapping(monkeypatch: pytest.MonkeyPatch, seen: dict[str, int]) -> None:
    real = copy_engine.create_manual_tabular_mapping

    def fail_after_first(session, **kwargs):
        if seen.get("mappings_started"):
            raise RuntimeError("mapping copy failed")
        seen["mappings_started"] = 1
        mapping = real(session, **kwargs)
        seen["mappings"] = 1
        return mapping

    monkeypatch.setattr(copy_engine, "create_manual_tabular_mapping", fail_after_first)


@pytest.mark.parametrize(
    ("install_failure", "earlier_steps"),
    [
        (_fail_copying_apps, {"entity_types", "tables", "mappings", "pipelines"}),
        (_fail_second_mapping, {"mappings"}),
    ],
    ids=["last_step", "midway_service"],
)
def test_a_failed_copy_rolls_back_every_step_already_taken(
    db_session: Session,
    template: TemplateWorld,
    target: Org,
    monkeypatch: pytest.MonkeyPatch,
    install_failure,
    earlier_steps: set[str],
) -> None:
    seen: dict[str, int] = {}
    install_failure(monkeypatch, seen)

    savepoint = db_session.begin_nested()
    with pytest.raises(RuntimeError, match="copy failed"):
        copy_into(db_session, template, target)
    # Earlier steps really wrote rows before the failure.
    assert earlier_steps <= set(seen)
    assert any(definition_counts(db_session, target.project).values())
    savepoint.rollback()

    assert not any(definition_counts(db_session, target.project).values())
    with tenant_scope(target.tenant_id):
        assert copy_markers(db_session, target.project.id) == []
    # The template is untouched.
    assert {
        kind: count
        for kind, count in definition_counts(db_session, template.org.project).items()
        if count
    } == EXPECTED_CREATED


# ---------------------------------------------------------------------------
# 5. Copied pipelines are paused
# ---------------------------------------------------------------------------


def test_every_copied_pipeline_is_paused(
    db_session: Session, template: TemplateWorld, target: Org
) -> None:
    assert template.scoring.triggers_enabled is True

    copy_into(db_session, template, target)
    db_session.commit()

    with tenant_scope(target.tenant_id), selected_branch_scope(None):
        copied = project_rows(db_session, ManagedPipelineDefinition, target.project.id)
    assert len(copied) == 2
    assert [definition.triggers_enabled for definition in copied] == [False, False]


def test_copy_marks_only_pipelines_with_ai_steps(
    db_session: Session, template: TemplateWorld, target: Org
) -> None:
    report = copy_into(db_session, template, target)
    with tenant_scope(target.tenant_id), selected_branch_scope(None):
        names = {
            row.id: row.name
            for row in project_rows(db_session, ManagedPipelineDefinition, target.project.id)
        }
    assert [names[item] for item in report.ai_pipeline_ids] == [ONTOLOGY_PIPELINE]
    assert [names[item] for item in report.non_ai_pipeline_ids] == [SCORING_PIPELINE]


def test_a_property_that_never_said_whether_it_changes_copies_as_one_flat_value(
    db_session: Session, template: TemplateWorld, target: Org
) -> None:
    # Written before every new property had to say whether it changes over time.
    legacy = [
        {key: value for key, value in prop.items() if key != PROPERTY_TEMPORAL}
        for prop in template.supplier_type.properties
    ]
    with tenant_scope(template.org.tenant_id), selected_branch_scope(None):
        template.supplier_type.properties = legacy
        db_session.add(template.supplier_type)
        db_session.commit()

    copy_into(db_session, template, target)
    db_session.commit()

    with tenant_scope(target.tenant_id), selected_branch_scope(None):
        copied = by_name(project_rows(db_session, EntityTypeDefinition, target.project.id))
    supplier = copied[template.supplier_type.name]
    assert [prop["name"] for prop in supplier.properties] == [prop["name"] for prop in legacy]
    assert all(prop[PROPERTY_TEMPORAL] is False for prop in supplier.properties)
