"""Updating an installed app template to a newer published version.

The template ``Pipeline CRM`` (``app_template_world``) is installed into a
builder project whose types have their own names. The template then changes
and is republished; each test plans the update, checks what the preview says,
applies it with the installer's answers and reads the builder project back.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from sqlmodel import Session, select

from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.app_templates import AppTemplateInstall
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.ontology_operations import OntologyOperationTypeDefinition
from backend.models.projects.projects import Project
from backend.models.workspaces.app import AppWorkspace
from backend.modules.app_templates import (
    AppTemplateConflict,
    AppTemplateError,
    InstallBindings,
    UpdatePlan,
    UpdateResolutions,
    execute_install,
    execute_update,
    installable_template,
    list_installs,
    plan_install,
    plan_update,
)
from backend.modules.app_templates.app_merge import FileResolution
from backend.modules.app_templates.catalog import publish_template
from backend.modules.app_workspaces.service import update_app_workspace
from backend.modules.ontology.entity_types.crud import update_type_definition
from backend.modules.ontology.operations import create_operation_type
from backend.modules.ontology.operations.operation_types import update_operation_type
from backend.tests.support.app_template_world import (
    BUILDER_BINDINGS,
    TEMPLATE_NAME,
    TemplateApp,
    bindings,
    build_builder_target,
    build_template_app,
    entity_type,
    props,
)
from backend.tests.support.definition_copy_world import Org, make_org
from backend.tests.support.self_serve_signup import configure_self_serve_signup

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("native_scratch_for_small_tests")]

NO_ANSWERS = InstallBindings(entity_types={}, relationship_types={})


@pytest.fixture(autouse=True)
def _storage_metering_inside_the_test_transaction(monkeypatch: pytest.MonkeyPatch) -> None:
    configure_self_serve_signup(monkeypatch)


@pytest.fixture
def template(db_session: Session) -> TemplateApp:
    return build_template_app(db_session, make_org(db_session, "Template"), visibility="everyone")


@pytest.fixture
def target(db_session: Session) -> Org:
    org = make_org(db_session, "Builder")
    build_builder_target(db_session, org)
    return org


@pytest.fixture
def installed(db_session: Session, template: TemplateApp, target: Org) -> AppTemplateInstall:
    project = target_project(db_session, target)
    row = installable_template(db_session, template.row.id, project)
    plan = plan_install(
        db_session, template_row=row, target=project, request=bindings(*BUILDER_BINDINGS)
    )
    return execute_install(db_session, plan, target.user.id)


def target_project(session: Session, org: Org) -> Project:
    with tenant_scope(org.tenant_id):
        project = session.get(Project, org.project.id)
    assert project is not None
    return project


def republish(session: Session, template: TemplateApp) -> None:
    with tenant_scope(template.org.tenant_id):
        publish_template(
            session,
            project=template.org.project,
            name=TEMPLATE_NAME,
            description="Deals, touches and follow ups.",
            visibility="everyone",
            category=None,
            actor_id=template.org.user.id,
            actor_is_system_admin=True,
        )


def edit_files(session: Session, org: Org, app: AppWorkspace, **files: str) -> None:
    with tenant_scope(org.tenant_id), selected_branch_scope(None):
        update_app_workspace(
            session,
            workspace=app,
            actor_id=org.user.id,
            expected_revision=app.revision,
            source_files={**app.source_files, **files},
        )
        session.flush()


def installed_app(session: Session, install: AppTemplateInstall) -> AppWorkspace:
    with tenant_scope(install.tenant_id):
        app = session.get(AppWorkspace, install.app_workspace_id)
    assert app is not None
    return app


def plan(
    session: Session,
    install: AppTemplateInstall,
    target: Org,
    answers: InstallBindings = NO_ANSWERS,
) -> UpdatePlan:
    return plan_update(
        session,
        install=install,
        target=target_project(session, target),
        to_version=None,
        answers=answers,
    )


def apply(session: Session, update: UpdatePlan, target: Org, **resolutions: Any) -> dict[str, Any]:
    return execute_update(
        session,
        update,
        UpdateResolutions(
            files=resolutions.get("files", {}),
            dependencies=resolutions.get("dependencies", {}),
            definitions=resolutions.get("definitions", {}),
        ),
        digest=update.digest,
        actor_id=target.user.id,
    )


def _named(session: Session, org: Org, model: Any, name: str) -> Any:
    with tenant_scope(org.tenant_id), selected_branch_scope(None):
        found = session.exec(
            select(model).where(model.project_id == org.project.id).where(model.name == name)
        ).all()
    assert len(found) == 1, (model, name, found)
    return found[0]


def operation(session: Session, org: Org, name: str) -> OntologyOperationTypeDefinition:
    return _named(session, org, OntologyOperationTypeDefinition, name)


def entity(session: Session, org: Org, name: str) -> EntityTypeDefinition:
    return _named(session, org, EntityTypeDefinition, name)


def add_deal_stage_and_close_operation(
    session: Session, template: TemplateApp
) -> OntologyOperationTypeDefinition:
    """Version 2: ``deal`` gains ``stage``, a new ``close_deal`` operation, and ids.ts names it."""
    org = template.org
    with tenant_scope(org.tenant_id), selected_branch_scope(None):
        deal = entity(session, org, "deal")
        update_type_definition(
            session,
            type_id=deal.id,
            properties=[*deal.properties, *props("stage")],
        )
        close = create_operation_type(
            session,
            project=org.project,
            name="close_deal",
            display_name="Close deal",
            target_entity_type="deal",
            allowed_source_states=["follow_up"],
            actor_id=org.user.id,
        )
        session.flush()
    edit_files(
        session,
        org,
        template.app,
        **{
            "src/ids.ts": template.app.source_files["src/ids.ts"]
            + f"export const CLOSE_DEAL = '{close.id}';\n"
        },
    )
    republish(session, template)
    return close


def test_an_unchanged_install_takes_the_whole_update(
    db_session: Session, template: TemplateApp, target: Org, installed: AppTemplateInstall
) -> None:
    project = target_project(db_session, target)
    (before,) = list_installs(db_session, project)
    assert (before["version"], before["latest_version"], before["update_available"]) == (
        1,
        1,
        False,
    )
    add_deal_stage_and_close_operation(db_session, template)
    (listed,) = list_installs(db_session, project)
    assert (listed["version"], listed["latest_version"], listed["update_available"]) == (
        1,
        2,
        True,
    )

    update = plan(db_session, installed, target)
    preview = update.preview
    assert preview["conflicts"] == 0
    assert [(change["target"], change["action"]) for change in preview["type_changes"]] == [
        ("builder_candidate", "apply")
    ]
    assert "stage" in preview["type_changes"][0]["summary"]
    assert {change["name"]: change["action"] for change in preview["definitions"]} == {
        "close_deal": "install"
    }
    assert {change["path"]: change["status"] for change in preview["files"]} == {
        "src/ids.ts": "updated",
        "lodge.template.json": "updated",
    }

    report = apply(db_session, update, target)

    candidate = entity(db_session, target, "builder_candidate")
    assert "stage" in [prop["name"] for prop in candidate.properties]
    close = operation(db_session, target, "close_deal")
    assert close.target_entity_type == "builder_candidate"
    files = installed_app(db_session, installed).source_files
    assert f"export const CLOSE_DEAL = '{close.id}';" in files["src/ids.ts"]
    assert json.loads(files["lodge.template.json"])["template"]["version"] == 2
    assert (report["from_version"], report["to_version"], report["fit_prompt"]) == (1, 2, None)
    (after,) = list_installs(db_session, project)
    assert (after["version"], after["update_available"]) == (2, False)
    assert after["last_updated_at"] is not None


def test_an_installer_edit_merges_and_a_later_update_keeps_it(
    db_session: Session, template: TemplateApp, target: Org, installed: AppTemplateInstall
) -> None:
    app = installed_app(db_session, installed)
    ids = app.source_files["src/ids.ts"]
    edit_files(db_session, target, app, **{"src/ids.ts": "// builder notes\n" + ids})
    add_deal_stage_and_close_operation(db_session, template)

    update = plan(db_session, installed, target)
    assert {change.path: change.status for change in update.app_merge.files}["src/ids.ts"] == (
        "merged"
    )
    apply(db_session, update, target)

    files = installed_app(db_session, installed).source_files
    assert files["src/ids.ts"].startswith("// builder notes\n")
    assert "CLOSE_DEAL" in files["src/ids.ts"]


def test_overlapping_edits_conflict_until_the_installer_resolves_them(
    db_session: Session, template: TemplateApp, target: Org, installed: AppTemplateInstall
) -> None:
    app = installed_app(db_session, installed)
    edit_files(db_session, target, app, **{"src/main.tsx": "// mine\n"})
    edit_files(db_session, template.org, template.app, **{"src/main.tsx": "// theirs\n"})
    republish(db_session, template)

    update = plan(db_session, installed, target)
    (conflict,) = update.app_merge.file_conflicts()
    assert (conflict.path, conflict.conflict) == ("src/main.tsx", "both_changed")
    assert "<<<<<<< yours\n// mine\n=======\n// theirs\n>>>>>>> template v2\n" in conflict.result
    with pytest.raises(AppTemplateError, match="Resolve the conflict in src/main.tsx"):
        apply(db_session, update, target)

    apply(db_session, update, target, files={"src/main.tsx": FileResolution("// both\n")})
    assert installed_app(db_session, installed).source_files["src/main.tsx"] == "// both\n"


def test_an_operation_both_sides_changed_is_a_conflict_only_the_installer_answers(
    db_session: Session, template: TemplateApp, target: Org, installed: AppTemplateInstall
) -> None:
    with tenant_scope(target.tenant_id), selected_branch_scope(None):
        update_operation_type(
            db_session,
            operation_type=operation(db_session, target, "log_touch"),
            project=target.project,
            display_name="Log a builder touch",
            actor_id=target.user.id,
        )
    with tenant_scope(template.org.tenant_id), selected_branch_scope(None):
        update_operation_type(
            db_session,
            operation_type=template.log_touch,
            project=template.org.project,
            display_name="Record touch",
            actor_id=template.org.user.id,
        )
        update_operation_type(
            db_session,
            operation_type=template.set_follow_up,
            project=template.org.project,
            description="Move the deal to follow up.",
            actor_id=template.org.user.id,
        )
    republish(db_session, template)

    update = plan(db_session, installed, target)
    actions = {change.name: change.action for change in update.definitions}
    assert actions == {"log_touch": "conflict", "set_follow_up": "update"}
    with pytest.raises(AppTemplateError, match="Choose yours or the template's"):
        apply(db_session, update, target)

    apply(db_session, update, target, definitions={template.log_touch.id: "yours"})
    assert operation(db_session, target, "log_touch").display_name == "Log a builder touch"
    following = operation(db_session, target, "set_follow_up")
    assert following.description == "Move the deal to follow up."
    assert following.target_entity_type == "builder_candidate"


def test_taking_the_template_side_of_an_operation_conflict(
    db_session: Session, template: TemplateApp, target: Org, installed: AppTemplateInstall
) -> None:
    with tenant_scope(target.tenant_id), selected_branch_scope(None):
        update_operation_type(
            db_session,
            operation_type=operation(db_session, target, "log_touch"),
            project=target.project,
            display_name="Log a builder touch",
            actor_id=target.user.id,
        )
    with tenant_scope(template.org.tenant_id), selected_branch_scope(None):
        update_operation_type(
            db_session,
            operation_type=template.log_touch,
            project=template.org.project,
            display_name="Record touch",
            actor_id=template.org.user.id,
        )
    republish(db_session, template)

    update = plan(db_session, installed, target)
    apply(db_session, update, target, definitions={template.log_touch.id: "template"})
    taken = operation(db_session, target, "log_touch")
    assert taken.display_name == "Record touch"
    assert taken.target_entity_type == "builder_candidate"


def test_a_template_change_to_how_an_action_is_approved_waits_for_the_installer(
    db_session: Session, template: TemplateApp, target: Org, installed: AppTemplateInstall
) -> None:
    before = operation(db_session, target, "set_follow_up").approval_policy
    with tenant_scope(template.org.tenant_id), selected_branch_scope(None):
        update_operation_type(
            db_session,
            operation_type=template.set_follow_up,
            project=template.org.project,
            approval_policy={"requires_approval": False, "allow_auto_execute": True},
            actor_id=template.org.user.id,
        )
    republish(db_session, template)

    update = plan(db_session, installed, target)
    (change,) = update.definitions
    assert (change.name, change.action) == ("set_follow_up", "conflict")
    assert "approval_policy" in change.summary
    with pytest.raises(AppTemplateError, match="Choose yours or the template's"):
        apply(db_session, update, target)

    apply(db_session, update, target, definitions={template.set_follow_up.id: "yours"})
    assert operation(db_session, target, "set_follow_up").approval_policy == before


def test_a_new_socket_needs_an_answer(
    db_session: Session, template: TemplateApp, target: Org, installed: AppTemplateInstall
) -> None:
    with tenant_scope(template.org.tenant_id), selected_branch_scope(None):
        entity_type(db_session, template.org, "company", properties=("domain",))
        db_session.flush()
    republish(db_session, template)

    unanswered = plan(db_session, installed, target)
    assert unanswered.unanswered == ["company"]
    assert [socket["name"] for socket in unanswered.new_sockets["entity_types"]] == ["company"]
    with pytest.raises(AppTemplateError, match="Choose bind, add or skip"):
        apply(db_session, unanswered, target)

    answered = plan(
        db_session,
        installed,
        target,
        bindings({"company": {"add": True}}, {}),
    )
    assert answered.unanswered == []
    apply(db_session, answered, target)
    assert entity(db_session, target, "company").properties[0]["name"] == "domain"
    bound = json.loads(installed_app(db_session, installed).source_files["lodge.template.json"])
    assert bound["entity_types"]["company"] == "company"
    assert bound["entity_types"]["deal"] == "builder_candidate"


def test_a_stale_preview_is_refused(
    db_session: Session, template: TemplateApp, target: Org, installed: AppTemplateInstall
) -> None:
    add_deal_stage_and_close_operation(db_session, template)
    reviewed = plan(db_session, installed, target)
    app = installed_app(db_session, installed)
    edit_files(db_session, target, app, **{"src/extra.ts": "export {};\n"})

    current = plan(db_session, installed, target)
    assert current.digest != reviewed.digest
    with pytest.raises(AppTemplateConflict, match="Review it again"):
        execute_update(
            db_session,
            current,
            UpdateResolutions(files={}, dependencies={}, definitions={}),
            digest=reviewed.digest,
            actor_id=target.user.id,
        )
    assert installed_app(db_session, installed).source_files.get("src/extra.ts") == "export {};\n"
    assert installed.updates == []


def test_a_preview_is_the_same_each_time(
    db_session: Session, template: TemplateApp, target: Org, installed: AppTemplateInstall
) -> None:
    add_deal_stage_and_close_operation(db_session, template)
    assert plan(db_session, installed, target).digest == plan(db_session, installed, target).digest


def test_an_install_without_a_recorded_base_never_overwrites_a_differing_file(
    db_session: Session, template: TemplateApp, target: Org, installed: AppTemplateInstall
) -> None:
    """An install from before versioning has an empty base: differing shared files conflict."""
    installed.base_app = {"source_files": {}, "source_directories": [], "dependencies": {}}
    db_session.add(installed)
    db_session.flush()
    add_deal_stage_and_close_operation(db_session, template)

    update = plan(db_session, installed, target)
    statuses = {change.path: change.status for change in update.app_merge.files}
    assert statuses["src/ids.ts"] == "conflict"
    assert all(status == "conflict" for status in statuses.values())


def test_an_install_on_the_latest_version_has_nothing_to_update(
    db_session: Session, target: Org, installed: AppTemplateInstall
) -> None:
    with pytest.raises(AppTemplateError, match="choose a later version"):
        plan(db_session, installed, target)
