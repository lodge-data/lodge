"""A click on a Slack message runs its action as the person who clicked, and only then."""

from __future__ import annotations

import hashlib
import hmac
import json
import time
import uuid
from types import SimpleNamespace
from urllib.parse import urlencode

import pytest
from sqlmodel import select

from backend.api.connectors import slack_click, slack_interactions
from backend.core.connectors.providers.slack.buttons import Pointer
from backend.models.access.users import TenantMembership, User, belongs_to
from backend.models.connectors.configs import ConnectorConfig
from backend.models.connectors.writeback_receipts import ConnectorWritebackReceipt
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import (
    STRATUM_OPERATIONAL,
    EntityTypeDefinition,
)
from backend.models.knowledge.ontology_operations import OntologyOperationRun
from backend.modules.permissions.members import add_member, remove_member
from backend.tests.support.http_fixtures import _create_user

pytestmark = pytest.mark.integration
URL = "/api/connectors/slack/interactions"
SECRET = "signing-secret"
TEAM = "T1"


class FakeSlack:
    def __init__(self, email: str) -> None:
        self.calls: list[tuple[str, dict]] = []
        self.team = TEAM
        self.user = {
            "team_id": TEAM,
            "is_email_confirmed": True,
            "profile": {"email": email},
        }

    def __call__(self, context, token, method, body=None, *, params=None, before_send=None):
        self.calls.append((method, body or params or {}))
        return {"team_id": self.team, "user": self.user}

    def sent(self, method: str) -> list[dict]:
        return [body for name, body in self.calls if name == method]


def _join(session, user: User, project) -> None:
    user.tenant_id = project.tenant_id
    session.add(user)
    session.flush()
    if not belongs_to(session, user, project.tenant_id):
        session.add(TenantMembership(user_id=user.id, tenant_id=project.tenant_id))
    session.commit()


@pytest.fixture
def world(admin_client, db_session, project, normal_user, admin_user, monkeypatch):
    _join(db_session, normal_user, project)
    add_member(
        db_session,
        project_id=project.id,
        user_id=normal_user.id,
        role="editor",
    )
    for name in ("task", "staff"):
        db_session.add(
            EntityTypeDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name=name,
                display_name=name.title(),
                stratum=STRATUM_OPERATIONAL,
                operational_config={
                    "enabled": True,
                    "initial_state": "open",
                    "states": [
                        {"name": "open", "display_name": "Open"},
                        {"name": "done", "display_name": "Done"},
                    ],
                },
            )
        )
    task, staff = (
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type=kind,
            canonical_name=name,
            properties={},
        )
        for kind, name in (("task", "Call back"), ("staff", "Ana"))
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
    db_session.add_all([task, staff, connector])
    db_session.commit()
    made = admin_client.post(
        "/api/ontology/operation-types",
        json={
            "project_id": str(project.id),
            "name": "finish_task",
            "display_name": "Finish",
            "target_entity_type": "task",
            "execution_adapter": "noop",
            "parameter_schema": {
                "type": "object",
                "additionalProperties": False,
                "properties": {"note": {"type": "string"}, "owner": {"type": "string"}},
            },
            "approval_policy": {"requires_approval": False, "allow_auto_execute": True},
            "effect_schema": {
                "version": 1,
                "effects": [
                    {
                        "kind": "update_target_properties",
                        "properties": {
                            "note": {"parameter": "note"},
                            "by": {"run": "executed_by"},
                        },
                    }
                ],
            },
        },
    )
    assert made.status_code == 201, made.text
    sending = admin_client.post(
        "/api/ontology/operation-runs",
        json={"operation_type_id": made.json()["id"], "target_entity_id": str(task.id)},
    )
    assert sending.status_code == 201, sending.text
    sending_id = uuid.UUID(sending.json()["id"])
    # The run that sent the message is finished, so it holds nothing open on the task.
    run = db_session.get(OntologyOperationRun, sending_id)
    run.status, run.executed_by = "succeeded", admin_user.id
    db_session.commit()

    slack = FakeSlack(normal_user.email)
    monkeypatch.setattr(slack_click, "call_slack", slack)
    monkeypatch.setattr(slack_click, "bot_token", lambda context, action: ("xoxb", TEAM))
    monkeypatch.setattr(slack_interactions, "signing_secret", lambda tenant: SECRET)

    def message(*buttons: dict) -> list[Pointer]:
        receipt = ConnectorWritebackReceipt(
            id=uuid.uuid4(),
            tenant_id=project.tenant_id,
            project_id=project.id,
            connector_id=connector.id,
            request_key=str(sending_id),
            request_hash="x",
            request={
                "record": {
                    "text": "Call her back",
                    "buttons": [
                        {
                            "label": "Done",
                            "action": "finish_task",
                            "record": str(task.id),
                            **button,
                        }
                        for button in buttons
                    ],
                }
            },
            response={"channel": "D1", "ts": "1.2"},
        )
        db_session.add(receipt)
        db_session.commit()
        return [
            Pointer(project.tenant_id, connector.id, receipt.id, index)
            for index in range(len(buttons))
        ]

    def click(
        pointer: Pointer, *, answers: dict | None = None, secret=SECRET, sealed=None, trigger=None
    ):
        payload = {"user": {"id": "U1"}, "trigger_id": trigger or f"t-{uuid.uuid4()}"}
        value = sealed if sealed is not None else pointer.seal()
        if answers is None:
            payload |= {"type": "block_actions", "actions": [{"value": value}]}
        else:
            view = {"id": f"V{uuid.uuid4()}", "private_metadata": value}
            payload |= {"type": "view_submission", "view": {**view, "state": {"values": answers}}}
        body = urlencode({"payload": json.dumps(payload)}).encode()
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

    def note() -> dict:
        db_session.expire_all()
        return dict(db_session.get(Entity, task.id).properties)

    return SimpleNamespace(
        slack=slack, message=message, click=click, note=note, staff=staff, sending_id=sending_id
    )


def test_a_button_runs_the_action_as_the_person_who_clicked(world, normal_user, db_session):
    [pointer] = world.message({"values": {"note": "Handled"}})

    assert world.click(pointer).status_code == 200

    assert world.note() == {"note": "Handled", "by": str(normal_user.id)}
    run = db_session.exec(
        select(OntologyOperationRun).where(OntologyOperationRun.id != world.sending_id)
    ).one()
    assert run.executed_by == normal_user.id
    [update] = world.slack.sent("chat.update")
    assert normal_user.display_name in update["blocks"][-1]["elements"][0]["text"]
    assert not any(block["type"] == "actions" for block in update["blocks"])


def test_a_button_that_asks_opens_a_form_and_the_answers_are_used(world):
    [pointer] = world.message(
        {"ask": [{"name": "note"}, {"name": "owner", "choose": "staff"}], "keep": True}
    )

    world.click(pointer)

    [opened] = world.slack.sent("views.open")
    choices = opened["view"]["blocks"][1]["element"]["options"]
    assert choices == [
        {"text": {"type": "plain_text", "text": "Ana"}, "value": str(world.staff.id)}
    ]
    assert world.note() == {}

    world.click(
        pointer,
        answers={
            "note": {"value": {"value": "Left a message"}},
            "owner": {"value": {"selected_option": {"value": str(world.staff.id)}}},
        },
    )

    assert world.note()["note"] == "Left a message"
    assert world.slack.sent("chat.update") == []
    assert "saved" in world.slack.sent("chat.postEphemeral")[-1]["text"]


@pytest.mark.parametrize("forgery", ["signature", "pointer"])
def test_a_forged_delivery_is_refused_before_anything_is_read(world, forgery):
    [pointer] = world.message({"values": {"note": "x"}})

    response = (
        world.click(pointer, secret="wrong")
        if forgery == "signature"
        else world.click(pointer, sealed="made-up")
    )

    assert response.status_code == 403
    assert world.slack.calls == [] and world.note() == {}


@pytest.mark.parametrize(
    "change",
    [
        {"is_email_confirmed": False},
        {"is_email_confirmed": None},
        {"team_id": "T2"},
        {"deleted": True},
        {"is_bot": True},
        {"profile": {}},
        {"profile": {"email": "stranger@example.test"}},
    ],
)
def test_someone_lodge_cannot_match_is_told_and_changes_nothing(world, change):
    [pointer] = world.message({"values": {"note": "x"}})
    world.slack.user |= change

    assert world.click(pointer).status_code == 200

    assert world.note() == {}
    assert "did not go through" in world.slack.sent("chat.postEphemeral")[0]["text"]


def test_someone_outside_the_organization_is_refused(world, db_session):
    outsider = _create_user(db_session, email="outsider@test.local")
    world.slack.user["profile"] = {"email": outsider.email}
    [pointer] = world.message({"values": {"note": "x"}})

    world.click(pointer)

    assert world.note() == {}
    assert "not a member" in world.slack.sent("chat.postEphemeral")[0]["text"]


def test_slack_repeating_a_click_does_not_run_it_twice(world, db_session):
    [pointer] = world.message({"values": {"note": "Once"}, "keep": True})

    world.click(pointer, trigger="same")
    world.click(pointer, trigger="same")

    runs = db_session.exec(
        select(OntologyOperationRun).where(OntologyOperationRun.id != world.sending_id)
    ).all()
    assert len(runs) == 1


def test_a_click_gives_no_access_the_person_does_not_have(
    world, db_session, project, normal_user, admin_user
):
    remove_member(db_session, project_id=project.id, user_id=normal_user.id)
    db_session.commit()
    [pointer] = world.message({"values": {"note": "x"}})

    world.click(pointer)

    assert world.note() == {}
    assert "do not have access" in world.slack.sent("chat.postEphemeral")[0]["text"]


def test_an_administrator_acts_from_slack_without_administrator_power(world, db_session, project):
    boss = _create_user(db_session, email="boss@test.local", is_admin=True)
    _join(db_session, boss, project)
    world.slack.user["profile"] = {"email": boss.email}
    [pointer] = world.message({"values": {"note": "x"}})

    world.click(pointer)

    assert world.note() == {}
    assert "do not have access" in world.slack.sent("chat.postEphemeral")[0]["text"]


def test_an_action_that_refuses_its_inputs_says_so_and_keeps_the_buttons(world):
    [pointer] = world.message({"values": {"unknown": "x"}})

    world.click(pointer)

    assert world.note() == {}
    assert world.slack.sent("chat.update") == []
    assert "did not go through" in world.slack.sent("chat.postEphemeral")[0]["text"]
