"""/lodge lists a person's forms, and a form runs its action as them."""

from __future__ import annotations

import hashlib
import hmac
import json
import time
import uuid
from types import SimpleNamespace
from urllib.parse import urlencode

import pytest
from sqlmodel import delete, select

from backend.api.connectors import slack_click, slack_commands, slack_interactions
from backend.core.authz.builtin_roles import BUILTIN_ROLE_CAPABILITIES
from backend.core.connectors.providers.slack.buttons import Pointer
from backend.core.connectors.providers.slack.forms import RECORD, SETTING
from backend.core.connectors.providers.slack.writeback import bot_token
from backend.core.connectors.security.crypto import encrypt_credentials
from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.access.role_definitions import RoleDefinition
from backend.models.access.users import TenantMembership
from backend.models.connectors.accounts import ConnectorAccount
from backend.models.connectors.configs import ConnectorConfig
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import (
    STRATUM_WORLD,
    EntityTypeDefinition,
)
from backend.models.knowledge.ontology_operations import OntologyOperationRun
from backend.models.project_branches import ProjectBranch
from backend.models.tenants.tenants import Tenant
from backend.modules.permissions.members import (
    add_member,
    add_member_with_role_id,
    remove_member,
)
from backend.tests.api.operations.test_slack_interactions import (
    SECRET,
    TEAM,
    URL,
    FakeSlack,
    _join,
)
from backend.tests.support.database_roles import owner_role
from backend.tests.support.http_fixtures import _create_user

pytestmark = pytest.mark.integration
FORM = {
    "label": "Log a visit",
    "ask": [
        {"name": "channel"},
        {"name": "note", "label": "What happened?"},
        {"name": "on"},
        {"name": "owner", "choose": "staff", "optional": True},
    ],
    "values": {"title": "{{channel}} with {{record}}", "on": "{{today}}"},
}


@pytest.fixture
def world(admin_client, db_session, project, normal_user, monkeypatch):
    _join(db_session, normal_user, project)
    add_member(db_session, project_id=project.id, user_id=normal_user.id, role="editor")
    for name in ("home", "staff"):
        db_session.add(
            EntityTypeDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name=name,
                display_name=name.title(),
                stratum=STRATUM_WORLD,
            )
        )
    home, staff = (
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type=kind,
            canonical_name=name,
            properties={},
        )
        for kind, name in (("home", "Elm Street"), ("staff", "Ana"))
    )
    connector = ConnectorConfig(
        project_id=project.id,
        tenant_id=project.tenant_id,
        connector_type="slack",
        display_name="Slack",
        credentials_encrypted="unused",
        config_json={"workspace_id": TEAM},
        status="active",
    )
    db_session.add_all([home, staff, connector])
    db_session.commit()

    def action(name: str, setting: dict | None):
        names = ("title", "note", "owner")
        properties = {
            **{key: {"type": "string"} for key in names},
            "channel": {"type": "string", "enum": ["in_person", "call"]},
            "on": {"type": "string", "format": "date"},
        }
        made = admin_client.post(
            "/api/ontology/operation-types",
            json={
                "project_id": str(project.id),
                "name": name,
                "display_name": name.replace("_", " ").title(),
                "target_entity_type": "home",
                "execution_adapter": "noop",
                "parameter_schema": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["title", "on", "channel"],
                    "properties": properties,
                    **({SETTING: setting} if setting is not None else {}),
                },
                "approval_policy": {"requires_approval": False, "allow_auto_execute": True},
                "effect_schema": {
                    "version": 1,
                    "effects": [
                        {
                            "kind": "update_target_properties",
                            "properties": {key: {"parameter": key} for key in properties},
                        }
                    ],
                },
            },
        )
        assert made.status_code == 201, made.text
        return uuid.UUID(made.json()["id"])

    visit = action("log_visit", FORM)
    action("not_offered", None)

    slack = FakeSlack(normal_user.email)
    answers: list[dict] = []
    monkeypatch.setattr(slack_click, "call_slack", slack)
    monkeypatch.setattr(slack_click, "bot_token", lambda context, action: ("xoxb", TEAM))
    monkeypatch.setattr(slack_interactions, "signing_secret", lambda tenant: SECRET)
    monkeypatch.setattr(slack_commands, "signing_secret", lambda tenant: SECRET)
    monkeypatch.setattr(slack_commands, "respond", lambda url, body: answers.append(body))

    def post(fields: dict, secret=SECRET):
        body = urlencode(fields).encode()
        stamp = str(int(time.time()))
        digest = hmac.new(secret.encode(), b"v0:" + stamp.encode() + b":" + body, hashlib.sha256)
        return admin_client.post(
            URL,
            content=body,
            headers={
                "content-type": "application/x-www-form-urlencoded",
                "x-slack-request-timestamp": stamp,
                "x-slack-signature": "v0=" + digest.hexdigest(),
            },
        )

    def command(team=TEAM, text="", **options):
        fields = {"command": "/lodge", "team_id": team, "user_id": "U1", "response_url": "r"}
        fields["text"] = text
        return post(fields, **options)

    def interact(kind: str, user="U1", **payload):
        body = {"type": kind, "user": {"id": user}, "trigger_id": "t", "response_url": "r"}
        return post({"payload": json.dumps({**body, **payload})})

    def opened(text="") -> dict:
        """Open the only listed form, as a person would."""
        command(text=text)
        [button] = [e for b in answers[-1]["blocks"] if "elements" in b for e in b["elements"]]
        interact("block_actions", actions=[{"value": button["value"]}])
        return slack.sent("views.open")[-1]["view"]

    def submit(view: dict, answered: dict, view_id="V1", view_hash="1"):
        values = {name: {"value": value} for name, value in answered.items()}
        sent = {**view, "id": view_id, "hash": view_hash, "state": {"values": values}}
        return interact("view_submission", view=sent)

    def properties() -> dict:
        db_session.expire_all()
        return dict(db_session.get(Entity, home.id).properties)

    complete = {
        RECORD: {"selected_option": {"value": str(home.id)}},
        "channel": {"selected_option": {"value": "in_person"}},
        "note": {"value": "Fixed the {{today}} door"},
        "on": {"selected_date": "2026-01-02"},
    }
    return SimpleNamespace(
        slack=slack,
        answers=answers,
        command=command,
        interact=interact,
        opened=opened,
        submit=submit,
        properties=properties,
        complete=complete,
        connector=connector,
        visit=visit,
        home=home,
        staff=staff,
    )


def test_the_command_lists_only_the_forms_offered_in_slack(world):
    response = world.command()

    assert response.status_code == 200
    assert response.content == b"", "Slack keeps this reply on screen after the form is done"
    [answer] = world.answers
    assert answer["response_type"] == "ephemeral"
    labels = [e["text"]["text"] for b in answer["blocks"] if "elements" in b for e in b["elements"]]
    assert labels == ["Log a visit"]


def test_a_form_opens_filled_in_and_saves_as_the_person(world, normal_user, db_session):
    view = world.opened()

    fields = {b["block_id"]: b["element"] for b in view["blocks"]}
    assert list(fields) == [RECORD, "channel", "note", "on", "owner"]
    assert fields[RECORD]["options"][0]["text"]["text"] == "Elm Street"
    assert fields["on"]["initial_date"]
    assert world.answers[-1] == {"delete_original": True}

    response = world.submit(view, world.complete)

    assert response.json()["response_action"] == "update"
    assert world.properties() == {
        "title": "In person with Elm Street",
        "note": "Fixed the {{today}} door",
        "on": "2026-01-02",
        "channel": "in_person",
    }
    [shown] = world.slack.sent("views.update")
    assert "Log a visit for Elm Street: saved." in str(shown["view"]["blocks"])
    assert db_session.exec(select(OntologyOperationRun)).one().executed_by == normal_user.id


def test_a_refused_form_comes_back_with_its_answers_and_can_be_corrected(world):
    view = world.opened()

    world.submit(view, {k: v for k, v in world.complete.items() if k != "channel"})

    assert world.properties() == {}
    back = world.slack.sent("views.update")[-1]["view"]
    assert "did not go through" in str(back["blocks"][0])
    note = next(b for b in back["blocks"] if b.get("block_id") == "note")
    assert note["element"]["initial_value"] == "Fixed the {{today}} door"

    world.submit(back, world.complete, view_hash="2")

    assert world.properties()["channel"] == "in_person"


def test_slack_repeating_a_form_does_not_save_it_twice(world, db_session):
    view = world.opened()

    world.submit(view, world.complete)
    world.submit(view, world.complete)

    assert len(db_session.exec(select(OntologyOperationRun)).all()) == 1


def test_a_long_list_is_searched_by_the_person_who_opened_the_form(world, db_session, project):
    db_session.add_all(
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="home",
            canonical_name=f"Oak {n}%",
            properties={},
        )
        for n in range(120)
    )
    db_session.commit()
    view = world.opened()
    assert view["blocks"][0]["element"]["type"] == "external_select"
    asked = len(world.slack.calls)

    def names(typed, user="U1", block=RECORD):
        found = world.interact(
            "block_suggestion", user=user, view=view, block_id=block, value=typed
        ).json()
        return [option["text"]["text"] for option in found["options"]]

    assert names("elm") == ["Elm Street"]
    assert len(names("%")) == 100
    assert names("an", block="owner") == ["Ana"]
    assert names("elm", user="U2") == []
    assert names("elm", block="note") == []
    assert len(world.slack.calls) == asked


@pytest.mark.parametrize("unsigned", [True, False])
def test_a_command_lodge_cannot_trust_or_place_reads_nothing(world, unsigned):
    response = world.command(secret="wrong") if unsigned else world.command(team="T9")

    assert response.status_code == (403 if unsigned else 200)
    assert unsigned or "not connected" in response.json()["text"]
    assert world.answers == [] and world.slack.calls == []


@pytest.mark.parametrize(("kind", "listed"), [("unknown", True), ("auth_revoked", False)])
def test_forms_stay_while_a_sync_is_retried_but_not_after_a_lost_sign_in(
    world, db_session, kind, listed
):
    """Lodge in no channel yet fails the sync, never the sign-in the forms use."""
    world.connector.status, world.connector.last_error_kind = "error", kind
    db_session.add(world.connector)
    db_session.commit()

    response = world.command()

    assert bool(world.answers) is listed
    assert ("not connected" in response.text) is not listed


def test_a_connection_that_only_claims_the_workspace_shows_nothing(world):
    """Its own sign-in is to another workspace, whatever its settings say."""
    world.slack.team = "T2"
    world.slack.user["team_id"] = "T2"

    world.command()

    assert "blocks" not in world.answers[-1]


def test_losing_access_after_opening_a_form_stops_it(world, db_session, project, normal_user):
    view = world.opened()
    remove_member(db_session, project_id=project.id, user_id=normal_user.id)
    db_session.commit()

    world.submit(view, world.complete)
    world.command()

    assert world.properties() == {}
    assert "do not have access" in str(world.slack.sent("views.update")[-1]["view"]["blocks"][0])
    assert "blocks" not in world.answers[-1]


def test_a_stranger_sees_no_forms(world, db_session):
    world.slack.user["profile"] = {"email": _create_user(db_session, email="x@test.local").email}

    world.command()

    assert "not a member" in world.answers[-1]["text"]


def test_a_click_cannot_run_an_action_that_is_not_offered(world, admin_client, project, db_session):
    listed = admin_client.get(
        "/api/ontology/operation-types", params={"project_id": str(project.id)}
    ).json()
    hidden = next(row["id"] for row in listed if row["name"] == "not_offered")
    pointer = Pointer(project.tenant_id, world.connector.id, uuid.UUID(hidden))

    world.interact("block_actions", actions=[{"value": pointer.seal()}])

    assert world.slack.sent("views.open") == []
    assert "no longer offered" in world.answers[-1]["text"]


def test_the_command_works_when_the_project_owner_is_outside_the_organization(
    world, db_session, project, normal_user, monkeypatch
):
    """The connection's real access check runs, as the person whose login it uses."""
    outsider = _create_user(db_session, email="outsider@test.local")
    account = ConnectorAccount(
        tenant_id=project.tenant_id,
        owner_user_id=normal_user.id,
        connector_type="slack",
        display_name="Slack",
        credentials_encrypted=encrypt_credentials({"access_token": "xoxb-real"}),
        provider_login="bot",
        provider_subject="B1",
        resource_config={"workspace_id": TEAM},
        audience="projects",
        project_ids=[str(project.id)],
        allowed_actions=["read", slack_click.ACTION],
        background_enabled=True,
        status="active",
    )
    db_session.add(account)
    db_session.flush()
    with owner_role(db_session):
        elsewhere = Tenant(name="Elsewhere", slug=f"else-{uuid.uuid4().hex}")
        db_session.add(elsewhere)
        db_session.flush()
        outsider.tenant_id = elsewhere.id
        db_session.add(outsider)
        db_session.flush()
        db_session.execute(
            delete(TenantMembership).where(
                TenantMembership.user_id == outsider.id,
                TenantMembership.tenant_id == project.tenant_id,
            )
        )
        world.connector.account_id = account.id
        project.owner_id = outsider.id
        db_session.add_all([world.connector, project])
        db_session.commit()
    monkeypatch.setattr(slack_click, "bot_token", bot_token)

    world.command()

    assert "blocks" in world.answers[-1], world.answers[-1]


@pytest.fixture
def branch(db_session, project, world, admin_client):
    row = ProjectBranch(
        tenant_id=project.tenant_id, project_id=project.id, name="Spring Cleanup", purpose="user"
    )
    db_session.add(row)
    db_session.commit()
    listed = admin_client.get(
        "/api/ontology/operation-types", params={"project_id": str(project.id)}
    ).json()
    hidden = next(item for item in listed if item["name"] == "not_offered")
    offered = admin_client.patch(
        f"/api/ontology/operation-types/{hidden['id']}",
        headers={"X-Lodge-Branch-Id": str(row.id)},
        json={
            "parameter_schema": {
                **hidden["parameter_schema"],
                SETTING: {**FORM, "label": "New form"},
            }
        },
    )
    assert offered.status_code == 200, offered.text
    return row


def _buttons(answer):
    return {
        e["text"]["text"]: e["value"]
        for b in answer["blocks"]
        if "elements" in b
        for e in b["elements"]
    }


def test_a_branch_form_is_tried_from_slack_and_leaves_main_alone(world, branch, db_session):
    world.command()
    blocks = world.answers[-1]["blocks"]
    assert [b["type"] for b in blocks] == ["section", "actions"] * 2
    assert "branch" not in str(blocks[0]) and "Spring Cleanup branch" in str(blocks[2])
    labels = [[e["text"]["text"] for e in blocks[n]["elements"]] for n in (1, 3)]
    assert labels == [["Log a visit"], ["New form"]], "a branch lists only what it changed"
    listed = _buttons(world.answers[-1])["New form"]

    world.command(text=" spring cleanup ")
    assert "Spring Cleanup branch" in str(world.answers[-1]["blocks"][0])
    buttons = _buttons(world.answers[-1])
    assert set(buttons) == {"Log a visit", "New form"}

    world.interact("block_actions", actions=[{"value": listed}])
    view = world.slack.sent("views.open")[-1]["view"]
    assert "saves on the Spring Cleanup branch, not Main" in str(view["blocks"][0])
    record = view["blocks"][1]["element"]["options"][0]["value"]
    answers = {**world.complete, RECORD: {"selected_option": {"value": record}}}
    world.submit(view, {k: v for k, v in answers.items() if k != "channel"})
    back = world.slack.sent("views.update")[-1]["view"]
    assert "not Main" in str(back["blocks"][1]), "a form sent back still says where it saves"
    world.submit(back, answers, view_hash="2")

    shown = str(world.slack.sent("views.update")[-1]["view"]["blocks"])
    assert "saved on the Spring Cleanup branch." in shown
    assert world.properties() == {}
    with project_branch_scope(branch.id):
        copy = db_session.exec(select(Entity).where(Entity.entity_type == "home")).one()
        assert copy.project_branch_id == branch.id
        assert copy.properties["channel"] == "in_person"


def test_a_branch_that_closed_after_the_form_opened_saves_nothing(world, branch, db_session):
    world.command(text="Spring Cleanup")
    value = _buttons(world.answers[-1])["New form"]
    world.interact("block_actions", actions=[{"value": value}])
    view = world.slack.sent("views.open")[-1]["view"]
    branch.status = "merged"
    db_session.add(branch)
    db_session.commit()

    world.submit(view, world.complete)

    assert "merged or closed" in str(world.slack.sent("views.update")[-1]["view"]["blocks"][0])
    assert world.properties() == {}
    world.command(text="Spring Cleanup")
    assert "blocks" not in world.answers[-1]


def test_an_unknown_branch_names_the_open_ones(world, branch):
    world.command(text="autumn")

    assert "no open branch with that name" in world.answers[-1]["text"]
    assert "Spring Cleanup" in world.answers[-1]["text"]


def test_forms_that_are_only_on_a_branch_need_no_branch_name(
    world, branch, db_session, admin_client, project
):
    admin_client.delete(f"/api/ontology/operation-types/{world.visit}")

    world.command()

    blocks = world.answers[-1]["blocks"]
    assert "Spring Cleanup branch" in str(blocks[0])
    assert list(_buttons(world.answers[-1])) == ["New form"]

    branch.status = "merged"
    db_session.add(branch)
    db_session.commit()
    world.command()
    assert "blocks" not in world.answers[-1]


def test_a_long_list_of_branches_says_how_to_see_the_rest(world, branch, monkeypatch):
    monkeypatch.setattr(slack_commands, "_BRANCHES_LISTED", 0)

    world.command()

    assert list(_buttons(world.answers[-1])) == ["Log a visit"]
    assert "Type /lodge and a branch's name" in str(world.answers[-1]["blocks"][-1])


def test_branch_forms_are_only_for_people_who_can_see_branches(
    world, branch, db_session, project, normal_user
):
    world.command()
    value = _buttons(world.answers[-1])["New form"]
    world.interact("block_actions", actions=[{"value": value}])
    view = world.slack.sent("views.open")[-1]["view"]
    # The same access as before, except for seeing branches.
    role = RoleDefinition(
        key="no_branches",
        name="No branches",
        scope="project",
        tenant_id=project.tenant_id,
        project_id=project.id,
        capabilities=sorted(BUILTIN_ROLE_CAPABILITIES["editor"] - {"branch.read", "branch.write"}),
    )
    db_session.add(role)
    db_session.flush()
    remove_member(db_session, project_id=project.id, user_id=normal_user.id)
    add_member_with_role_id(
        db_session, project_id=project.id, user_id=normal_user.id, role_id=role.id
    )
    db_session.commit()
    opened = len(world.slack.sent("views.open"))

    world.command()
    assert list(_buttons(world.answers[-1])) == ["Log a visit"]
    assert "Spring Cleanup" not in str(world.answers[-1])

    for name in ("Spring Cleanup", "autumn"):
        world.command(text=name)
        assert "do not have access" in world.answers[-1]["text"]
        assert "Spring Cleanup" not in str(world.answers[-1])

    world.interact("block_actions", actions=[{"value": value}])
    assert len(world.slack.sent("views.open")) == opened
    world.submit(view, world.complete)
    shown = world.slack.sent("views.update")[-1]["view"]["blocks"]
    assert "do not have access" in str(shown[0])
    assert db_session.exec(select(OntologyOperationRun)).all() == []
