"""Publishing app templates and listing what a project may install.

Covers visibility (an organization template stays in its organization, an
``everyone`` template needs a system administrator), the publish refusals
(foreign references, other than exactly one app), republishing and
unpublishing, and the socket listing with suggested bindings.
"""

from __future__ import annotations

import json
import uuid

import pytest
from sqlmodel import Session

from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.app_templates import AppTemplate
from backend.models.base import utcnow
from backend.models.projects.projects import Project
from backend.modules.app_templates import (
    AppTemplateError,
    AppTemplateForbidden,
    AppTemplateNotFound,
    active_template,
    installable_template,
    list_installable,
    publish_template,
    template_card,
    unpublish_template,
)
from backend.modules.app_templates.catalog import latest_version, template_version
from backend.modules.app_templates.content import read_installable
from backend.modules.app_templates.selection import select_app
from backend.modules.app_workspaces.service import DEFAULT_SOURCE_FILES, create_app_workspace
from backend.tests.support.app_template_world import (
    TEMPLATE_NAME,
    build_builder_target,
    build_template_app,
    build_template_content,
    entity_type,
)
from backend.tests.support.definition_copy_world import Org, make_org
from backend.tests.support.self_serve_signup import configure_self_serve_signup

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("native_scratch_for_small_tests")]


@pytest.fixture(autouse=True)
def _storage_metering_inside_the_test_transaction(monkeypatch: pytest.MonkeyPatch) -> None:
    configure_self_serve_signup(monkeypatch)


def project(session: Session, org: Org) -> Project:
    with tenant_scope(org.tenant_id):
        found = session.get(Project, org.project.id)
    assert found is not None
    return found


def second_project(session: Session, org: Org) -> Project:
    with tenant_scope(org.tenant_id):
        other = Project(
            name="Second project", owner_id=org.user.id, tenant_id=org.tenant_id, description=""
        )
        session.add(other)
        session.flush()
    return other


def listed(session: Session, target: Project) -> dict[str, dict]:
    return {item["name"]: item for item in list_installable(session, target)}


def test_an_organization_template_stays_in_its_organization(db_session: Session) -> None:
    owner = make_org(db_session, "Owner")
    template = build_template_app(db_session, owner)
    stranger = make_org(db_session, "Stranger")

    assert TEMPLATE_NAME not in listed(db_session, project(db_session, stranger))
    with pytest.raises(AppTemplateNotFound):
        installable_template(db_session, template.row.id, project(db_session, stranger))

    sibling = second_project(db_session, owner)
    card = listed(db_session, sibling)[TEMPLATE_NAME]
    assert card["visibility"] == "organization"
    assert installable_template(db_session, template.row.id, sibling).id == template.row.id
    # The template project itself never lists its own template.
    assert TEMPLATE_NAME not in listed(db_session, project(db_session, owner))


def test_an_everyone_template_lists_its_sockets_and_suggestions(db_session: Session) -> None:
    owner = make_org(db_session, "Owner")
    template = build_template_app(db_session, owner, visibility="everyone")
    target = make_org(db_session, "Builder")
    build_builder_target(db_session, target)

    card = listed(db_session, project(db_session, target))[TEMPLATE_NAME]
    assert card["id"] == str(template.row.id)
    assert card["organization_name"].startswith("Owner ")
    entity = {item["name"]: item for item in card["entity_types"]}
    # display name "Deal" matches; alias "touch" matches; nothing for person.
    assert entity["deal"]["suggestion"] == "builder_candidate"
    assert entity["deal"]["states"] == ["open", "follow_up"]
    assert entity["deal"]["properties"] == ["amount", "next_action"]
    assert entity["touch"]["suggestion"] == "builder_touch"
    assert entity["person"]["suggestion"] is None
    relationship = card["relationship_types"][0]
    assert relationship["name"] == "deal_touch"
    assert relationship["from_entity_type"] == "touch"
    # No relationship of that name, alias or display name exists in the target.
    assert relationship["suggestion"] is None


def test_everyone_visibility_needs_a_system_administrator(db_session: Session) -> None:
    owner = make_org(db_session, "Owner")
    template = build_template_app(db_session, owner)
    with pytest.raises(AppTemplateForbidden, match="system administrator"):
        publish_template(
            db_session,
            project=project(db_session, owner),
            name=TEMPLATE_NAME,
            description=None,
            visibility="everyone",
            category=None,
            actor_id=owner.user.id,
            actor_is_system_admin=False,
        )
    assert active_template(db_session, owner.project.id).visibility == "organization"
    assert template.row.visibility == "organization"


def test_publish_files_the_template_under_its_category(db_session: Session) -> None:
    owner = make_org(db_session, "Owner")
    build_template_app(db_session, owner)
    row = publish_template(
        db_session,
        project=project(db_session, owner),
        name=TEMPLATE_NAME,
        description=None,
        visibility="organization",
        category="sales",
        actor_id=owner.user.id,
        actor_is_system_admin=False,
    )
    assert template_card(row)["category"] == "sales"
    (listed,) = list_installable(db_session, second_project(db_session, owner))
    assert listed["category"] == "sales"


def test_publish_refuses_an_unknown_category(db_session: Session) -> None:
    owner = make_org(db_session, "Owner")
    build_template_app(db_session, owner)
    with pytest.raises(AppTemplateError, match="category must be one of"):
        publish_template(
            db_session,
            project=project(db_session, owner),
            name=TEMPLATE_NAME,
            description=None,
            visibility="organization",
            category="games",
            actor_id=owner.user.id,
            actor_is_system_admin=False,
        )
    assert active_template(db_session, owner.project.id).category is None


def test_publish_refuses_a_foreign_reference_and_names_the_item(db_session: Session) -> None:
    owner = make_org(db_session, "Owner")
    stray = uuid.uuid4()
    with pytest.raises(AppTemplateError) as refused:
        build_template_app(db_session, owner, extra_source=f"export const STRAY = '{stray}';\n")
    message = str(refused.value)
    assert "cannot be published" in message
    assert f"app 'Deal board' refers to an object outside the template ({stray})" in message
    assert active_template(db_session, owner.project.id) is None


def test_publish_refuses_a_project_without_exactly_one_app(db_session: Session) -> None:
    owner = make_org(db_session, "Owner")
    build_template_app(db_session, owner)
    with tenant_scope(owner.tenant_id), selected_branch_scope(None):
        create_app_workspace(
            db_session,
            project_id=owner.project.id,
            tenant_id=owner.tenant_id,
            actor_id=owner.user.id,
            name="Second app",
            source_files=dict(DEFAULT_SOURCE_FILES),
        )
    with pytest.raises(AppTemplateError, match=r"exactly one app.*'Deal board', 'Second app'"):
        publish_template(
            db_session,
            project=project(db_session, owner),
            name=TEMPLATE_NAME,
            description=None,
            visibility="organization",
            category=None,
            actor_id=owner.user.id,
            actor_is_system_admin=False,
        )


def test_republish_updates_the_card_and_unpublish_archives_it(db_session: Session) -> None:
    owner = make_org(db_session, "Owner")
    template = build_template_app(db_session, owner)
    again = publish_template(
        db_session,
        project=project(db_session, owner),
        name="  CRM  ",
        description="  Renamed  ",
        visibility="organization",
        category=None,
        actor_id=owner.user.id,
        actor_is_system_admin=False,
    )
    assert again.id == template.row.id
    assert (again.name, again.description) == ("CRM", "Renamed")
    assert template_card(again)["category"] is None

    archived = unpublish_template(db_session, owner.project.id)
    assert archived.archived_at is not None
    assert active_template(db_session, owner.project.id) is None
    with pytest.raises(AppTemplateNotFound):
        installable_template(db_session, template.row.id, second_project(db_session, owner))
    with pytest.raises(AppTemplateNotFound):
        unpublish_template(db_session, owner.project.id)

    restored = publish_template(
        db_session,
        project=project(db_session, owner),
        name=TEMPLATE_NAME,
        description=None,
        visibility="organization",
        category=None,
        actor_id=owner.user.id,
        actor_is_system_admin=False,
    )
    assert restored.id == template.row.id
    assert restored.archived_at is None


def test_each_changed_publish_keeps_an_immutable_version(db_session: Session) -> None:
    owner = make_org(db_session, "Owner")
    template = build_template_app(db_session, owner)
    first = latest_version(db_session, template.row)
    assert (template.row.version, first.version) == (1, 1)
    assert [entry["label"] for entry in first.definition["agent_tasks"]] == ["summarize"]

    # Republishing unchanged definitions edits the card and keeps the version.
    assert publish(db_session, owner).version == 1

    with tenant_scope(owner.tenant_id), selected_branch_scope(None):
        template.agent_task.archived_at = utcnow()
        db_session.add(template.agent_task)
        db_session.flush()
    republished = publish(db_session, owner)
    second = latest_version(db_session, republished)
    assert (republished.version, second.version) == (2, 2)
    assert second.definition["agent_tasks"] == []
    assert second.contents["agent_tasks"] == []
    # Version 1 is unchanged: installs on it still have their base.
    assert [
        entry["label"]
        for entry in template_version(db_session, republished, 1).definition["agent_tasks"]
    ] == ["summarize"]
    # The connector crosses as configuration only.
    (connector,) = second.definition["connectors"]
    assert connector["payload"] == {
        "connector_type": "google_drive",
        "display_name": "CRM Drive",
        "config_json": {},
    }


def _select_with_bindings(session: Session, owner: Org, bindings_file: str) -> list[str]:
    """Entity types the publisher's package for the app would carry."""
    content = build_template_content(
        session, owner, extra_files={"lodge.template.json": bindings_file}
    )
    app_id = content["app"].id
    with tenant_scope(owner.tenant_id), selected_branch_scope(None):
        selection = select_app(
            read_installable(session, project(session, owner), app_id), app_id, []
        )
    return sorted(asset.label for asset in selection.template.entity_types)


def test_publishing_an_app_packages_every_type_its_bindings_file_names(
    db_session: Session,
) -> None:
    """An app that reads its names through lodge.template.json, and never
    writes a type's id in its code, still publishes with every bound type."""
    owner = make_org(db_session, "Owner")
    with tenant_scope(owner.tenant_id), selected_branch_scope(None):
        entity_type(db_session, owner, "research_brief", properties=("notes",))
        entity_type(db_session, owner, "unused_type")
    bindings_file = json.dumps(
        {
            "template": {"id": None, "name": TEMPLATE_NAME},
            "entity_types": {"research_brief": "research_brief", "skipped": None},
            "relationship_types": {},
            "operations": {},
        }
    )
    labels = _select_with_bindings(db_session, owner, bindings_file)
    assert "research_brief" in labels
    assert "unused_type" not in labels


def test_publishing_an_app_refuses_a_bindings_file_that_is_not_json(db_session: Session) -> None:
    owner = make_org(db_session, "Owner")
    with pytest.raises(AppTemplateError, match="lodge.template.json is not valid JSON"):
        _select_with_bindings(db_session, owner, "{not json")


def test_publish_refuses_a_reference_to_an_archived_definition(db_session: Session) -> None:
    owner = make_org(db_session, "Owner")
    template = build_template_app(db_session, owner)
    with tenant_scope(owner.tenant_id), selected_branch_scope(None):
        template.set_follow_up.status = "archived"
        db_session.add(template.set_follow_up)
        db_session.flush()
    with pytest.raises(AppTemplateError) as refused:
        publish(db_session, owner)
    message = str(refused.value)
    assert (
        f"app 'Deal board' refers to an object outside the template ({template.set_follow_up.id})"
        in message
    )
    assert "rule 'Follow up open deals' refers to" in message


def publish(session: Session, owner: Org) -> AppTemplate:
    return publish_template(
        session,
        project=project(session, owner),
        name=TEMPLATE_NAME,
        description=None,
        visibility="organization",
        category=None,
        actor_id=owner.user.id,
        actor_is_system_admin=False,
    )
