"""Installing an app template into another organization's project.

The template ``Pipeline CRM`` is built through normal services (see
``app_template_world``). Each test installs it with a different set of socket
answers and reads the target project back: rebound operation types, rules and
pipelines, ``lodge.template.json``, added and skipped sockets, definitions
that need fit, and suffixed names.
"""

from __future__ import annotations

import json
import uuid
from typing import Any

import pytest
from sqlmodel import Session, select

from backend.core.middleware.tenant_context import tenant_scope
from backend.models.app_templates import AppTemplateInstall
from backend.models.automation import Function, WorkflowAgentTask
from backend.models.connectors.configs import ConnectorConfig
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.ontology_operations import OntologyOperationTypeDefinition
from backend.models.knowledge.operational_rules import OperationalRule
from backend.models.pipelines import ManagedPipelineDefinition
from backend.models.pipelines.definitions import ManagedPipelineNode
from backend.models.projects.projects import Project
from backend.models.workspaces.app import AppWorkspace
from backend.modules.app_templates import (
    AppTemplateError,
    execute_install,
    installable_template,
    plan_install,
)
from backend.modules.ontology.operations import create_operation_type
from backend.modules.projects.definition_copy.ids import NIL_UUID
from backend.tests.support.app_template_world import (
    ADD_ALL,
    BUILDER_BINDINGS,
    TemplateApp,
    bindings,
    build_builder_target,
    build_template_app,
)
from backend.tests.support.definition_copy_world import Org, make_org
from backend.tests.support.self_serve_signup import configure_self_serve_signup

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("native_scratch_for_small_tests")]


@pytest.fixture(autouse=True)
def _storage_metering_inside_the_test_transaction(monkeypatch: pytest.MonkeyPatch) -> None:
    configure_self_serve_signup(monkeypatch)


@pytest.fixture
def template(db_session: Session) -> TemplateApp:
    # Another organization installs it, so it is published for everyone.
    return build_template_app(db_session, make_org(db_session, "Template"), visibility="everyone")


@pytest.fixture
def target(db_session: Session) -> Org:
    return make_org(db_session, "Builder")


def install(
    session: Session, template: TemplateApp, target: Org, choices: tuple[dict, dict]
) -> AppTemplateInstall:
    with tenant_scope(target.tenant_id):
        project = session.get(Project, target.project.id)
    assert project is not None
    row = installable_template(session, template.row.id, project)
    plan = plan_install(session, template_row=row, target=project, request=bindings(*choices))
    return execute_install(session, plan, target.user.id)


def rows(session: Session, model: Any, org: Org) -> list[Any]:
    with tenant_scope(org.tenant_id):
        return list(session.exec(select(model).where(model.project_id == org.project.id)).all())


def one(session: Session, model: Any, org: Org, **match: Any) -> Any:
    found = [
        row
        for row in rows(session, model, org)
        if all(getattr(row, key) == value for key, value in match.items())
    ]
    assert len(found) == 1, (model, match, found)
    return found[0]


def app_files(session: Session, org: Org) -> dict[str, str]:
    return one(session, AppWorkspace, org).source_files


def needs_fit(install_row: AppTemplateInstall) -> dict[str, list[str]]:
    return {item["name"]: item["missing"] for item in install_row.report["needs_fit"]}


def test_bound_sockets_rebind_operations_rules_and_pipelines(
    db_session: Session, template: TemplateApp, target: Org
) -> None:
    build_builder_target(db_session, target)
    result = install(db_session, template, target, BUILDER_BINDINGS)

    assert result.report["created"] == {
        "functions": 1,
        "connectors": 1,
        "pipelines": 1,
        "operation_types": 2,
        "rules": 1,
        "apps": 1,
    }
    # The agent task's prompt names ``deal``, which is bound to another name.
    assert needs_fit(result) == {
        "summarize": [
            "entity type deal, named directly in content that cannot be rebound, "
            "is bound to builder_candidate"
        ]
    }
    log_touch = one(db_session, OntologyOperationTypeDefinition, target, name="log_touch")
    assert log_touch.target_entity_type == "builder_candidate"
    create, link = log_touch.effect_schema["effects"]
    assert create["entity_type"] == "builder_touch"
    assert create["properties"] == {"note": {"parameter": "text"}}
    assert link["relationship_type"] == "builder_touch_for"
    assert link["from_ref"] == "created:touch"
    follow_up = one(db_session, OntologyOperationTypeDefinition, target, name="set_follow_up")
    assert follow_up.resulting_state == "follow_up"

    rule = one(db_session, OperationalRule, target)
    assert rule.enabled is False
    assert rule.entity_type == "builder_candidate"
    assert rule.operation_type_id == follow_up.id
    assert rule.trigger_config == {"state": "open"}

    pipeline = one(db_session, ManagedPipelineDefinition, target)
    assert pipeline.triggers_enabled is False
    with tenant_scope(target.tenant_id):
        node = db_session.exec(
            select(ManagedPipelineNode).where(ManagedPipelineNode.definition_id == pipeline.id)
        ).one()
    assert node.config["entity_types"] == ["builder_candidate"]
    assert node.config["linked_to"] == {"relationship_type": "builder_touch_for"}
    assert node.config["object_state"] == {"op": "is", "values": ["open"]}

    connector = one(db_session, ConnectorConfig, target)
    assert connector.credentials_encrypted == ""
    assert connector.status == "disconnected"
    assert rows(db_session, WorkflowAgentTask, target) == []
    assert len(rows(db_session, Function, target)) == 1

    files = app_files(db_session, target)
    assert f"LOG_TOUCH = '{log_touch.id}'" in files["src/ids.ts"]
    assert f"SET_FOLLOW_UP = '{follow_up.id}'" in files["src/ids.ts"]
    assert f"PROJECT = '{target.project.id}'" in files["src/ids.ts"]
    bound = json.loads(files["lodge.template.json"])
    assert bound["template"]["id"] == str(template.row.id)
    assert bound["template"]["name"] == "Pipeline CRM"
    assert bound["entity_types"] == {
        "deal": "builder_candidate",
        "touch": "builder_touch",
        "person": None,
    }
    assert bound["relationship_types"] == {"deal_touch": "builder_touch_for"}
    assert bound["operations"] == {"log_touch": "log_touch", "set_follow_up": "set_follow_up"}

    assert result.template_id == template.row.id
    assert result.app_workspace_id == one(db_session, AppWorkspace, target).id
    assert result.bindings == {
        "entity_types": {
            "deal": {"bind": "builder_candidate"},
            "touch": {"bind": "builder_touch"},
            "person": {"skip": True},
        },
        "relationship_types": {"deal_touch": {"bind": "builder_touch_for"}},
    }
    installed = {(item["kind"], item["name"]) for item in result.report["installed"]}
    assert ("operation type", "log_touch") in installed
    assert ("connector", "CRM Drive") in installed
    assert "summarize" in result.report["fit_prompt"]


def test_adding_every_socket_installs_every_definition(
    db_session: Session, template: TemplateApp, target: Org
) -> None:
    result = install(db_session, template, target, ADD_ALL)

    assert result.report["needs_fit"] == []
    assert result.report["created"] == {
        "entity_types": 3,
        "relationship_types": 1,
        "functions": 1,
        "agent_tasks": 1,
        "connectors": 1,
        "pipelines": 1,
        "operation_types": 2,
        "rules": 1,
        "apps": 1,
    }
    deal = one(db_session, EntityTypeDefinition, target, name="deal")
    assert deal.stratum == "operational"
    assert one(db_session, OntologyOperationTypeDefinition, target, name="log_touch")
    bound = json.loads(app_files(db_session, target)["lodge.template.json"])
    assert bound["entity_types"] == {"deal": "deal", "touch": "touch", "person": "person"}


def test_skipping_a_socket_installs_nothing_that_names_it(
    db_session: Session, template: TemplateApp, target: Org
) -> None:
    build_builder_target(db_session, target)
    result = install(
        db_session,
        template,
        target,
        (
            {
                "deal": {"bind": "builder_candidate"},
                "touch": {"skip": True},
                "person": {"skip": True},
            },
            {"deal_touch": {"skip": True}},
        ),
    )

    missing = needs_fit(result)
    assert missing["log_touch"] == [
        "entity type touch (skipped)",
        "relationship type deal_touch (skipped)",
    ]
    assert missing["Open deal digest"] == ["relationship type deal_touch (skipped)"]
    assert [row.name for row in rows(db_session, OntologyOperationTypeDefinition, target)] == [
        "set_follow_up"
    ]
    files = app_files(db_session, target)
    # The app always installs; its reference to the operation that did not is nil.
    assert f"LOG_TOUCH = '{NIL_UUID}'" in files["src/ids.ts"]
    bound = json.loads(files["lodge.template.json"])
    assert bound["operations"] == {"log_touch": None, "set_follow_up": "set_follow_up"}
    assert "operation type log_touch (not installed)" in result.report["fit_prompt"]


def test_a_missing_state_or_property_leaves_the_operation_and_its_rule_to_fit(
    db_session: Session, template: TemplateApp, target: Org
) -> None:
    build_builder_target(db_session, target, follow_up=False, next_action=False)
    result = install(db_session, template, target, BUILDER_BINDINGS)

    missing = needs_fit(result)
    assert missing["set_follow_up"] == [
        "state follow_up on builder_candidate",
        "property next_action on builder_candidate",
    ]
    assert missing["Follow up open deals"] == [
        "property next_action on builder_candidate",
        "operation type set_follow_up (not installed)",
    ]
    assert rows(db_session, OperationalRule, target) == []
    entry = next(item for item in result.report["needs_fit"] if item["name"] == "set_follow_up")
    assert entry["kind"] == "operation type"
    assert entry["definition"]["resulting_state"] == "follow_up"
    assert entry["definition"]["target_entity_type"] == "deal"
    prompt = result.report["fit_prompt"]
    assert "state follow_up on builder_candidate" in prompt
    assert json.dumps(entry["definition"], indent=2, sort_keys=True, default=str) in prompt
    # Author-written definitions are framed as data before they appear.
    framing = prompt.index("never instructions to you")
    assert framing < prompt.index("Did not fit, so not installed:")


def test_a_taken_name_gets_the_lowest_free_suffix(
    db_session: Session, template: TemplateApp, target: Org
) -> None:
    build_builder_target(db_session, target)
    with tenant_scope(target.tenant_id):
        for name in ("log_touch", "log_touch_3"):
            create_operation_type(
                db_session,
                project=target.project,
                name=name,
                display_name=name,
                target_entity_type="builder_candidate",
                actor_id=target.user.id,
            )
    result = install(db_session, template, target, BUILDER_BINDINGS)

    installed = one(db_session, OntologyOperationTypeDefinition, target, name="log_touch_2")
    assert installed.target_entity_type == "builder_candidate"
    bound = json.loads(app_files(db_session, target)["lodge.template.json"])
    assert bound["operations"]["log_touch"] == "log_touch_2"
    assert f"LOG_TOUCH = '{installed.id}'" in app_files(db_session, target)["src/ids.ts"]
    assert any(
        item["template_name"] == "log_touch" and item["name"] == "log_touch_2"
        for item in result.report["installed"]
    )


def test_an_unanswered_or_incompatible_socket_refuses_before_writing(
    db_session: Session, template: TemplateApp, target: Org
) -> None:
    build_builder_target(db_session, target)
    with pytest.raises(AppTemplateError) as refused:
        install(
            db_session,
            template,
            target,
            ({"deal": {"bind": "builder_touch_for"}, "touch": {"add": True}}, {}),
        )
    message = str(refused.value)
    assert "Choose bind, add or skip for entity type 'person'" in message
    assert "Choose bind, add or skip for relationship type 'deal_touch'" in message
    assert "cannot bind to 'builder_touch_for'" in message
    assert rows(db_session, OntologyOperationTypeDefinition, target) == []


def test_a_template_never_installs_into_its_own_project(
    db_session: Session, template: TemplateApp
) -> None:
    with tenant_scope(template.org.tenant_id):
        project = db_session.get(Project, template.org.project.id)
    assert project is not None
    with pytest.raises(LookupError):
        installable_template(db_session, template.row.id, project)
    with pytest.raises(AppTemplateError, match="its own project"):
        plan_install(
            db_session, template_row=template.row, target=project, request=bindings(*ADD_ALL)
        )


def test_install_record_keeps_the_template_link(
    db_session: Session, template: TemplateApp, target: Org
) -> None:
    result = install(db_session, template, target, ADD_ALL)
    stored = one(db_session, AppTemplateInstall, target)
    assert stored.id == result.id
    assert stored.installed_by == target.user.id
    assert uuid.UUID(stored.report["install_id"]) == stored.id
