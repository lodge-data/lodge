"""What a branch wrote about its assets is Main's after the merge.

On top of the season branch (``scenario.py``), with Main's own annotations in
place first (a note, a ``conference`` field value and a ``core`` tag on the Box
scores table), the branch:

- edits Main's note and field value (in its own rows) and tags the Box scores
  table ``scouted`` (``core`` is already on it: refused);
- notes, tags and pins the Scouting notes table it created;
- records the Scouting table as context of an agent conversation;
- runs an engagement plan that parks its merge gate;
- attaches a file to a document workspace Main has;
- bookmarks the Scouting table, and the Ducks by the id of the working copy
  its edit made (a route accepts either id).

The branch reads one note and one value per field (its own over Main's) and
cannot delete Main's note. After the merge Main reads, through the same
endpoints, what the branch read: notes, field values, tags, pins, the agent's
context assets, the attachment, and the engagement, whose merge gate the merge
cleared.
"""

from __future__ import annotations

import io
import json
import uuid
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, col, select

from backend.core.agent.agent_project_assets import load_agent_project_assets
from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.automation import AgentProjectAsset
from backend.models.communications.conversations import Conversation
from backend.models.documents.workspace_attachments import DocumentWorkspaceAttachment
from backend.models.documents.workspaces import DocumentWorkspace
from backend.modules.agent_engagements.service import create_engagement, park_gate
from backend.modules.project_branches import merge_layered
from backend.modules.project_branches.merged_history import labelled_counts
from backend.scripts.repairs import repair_merged_branch_history as repair
from backend.tests.acceptance.branches import scenario as fixture_scenario
from backend.tests.acceptance.branches.repaired_merge import MERGE_PATHS, merge_via
from backend.tests.integration.branches.branch_merge_helpers import commit_everything
from backend.tests.support.branch_worker import operator_role


def _ok(response: Any) -> Any:
    assert response.status_code in (200, 201, 204), response.text
    return response.json() if response.status_code != 204 else None


class Annotator:
    def __init__(self, client: TestClient, scenario: fixture_scenario.Scenario) -> None:
        self.client = client
        self.project = str(scenario.project.id)

    def note(self, asset_id: Any, body: str, headers: dict[str, str]) -> None:
        _ok(
            self.client.put(
                f"/api/projects/{self.project}/notes",
                headers=headers,
                json={"asset_kind": "datatable", "asset_id": str(asset_id), "body": body},
            )
        )

    def field(self, asset_id: Any, value: str, headers: dict[str, str]) -> None:
        _ok(
            self.client.put(
                f"/api/projects/{self.project}/custom-fields",
                headers=headers,
                json={
                    "asset_kind": "datatable",
                    "asset_id": str(asset_id),
                    "field_name": "conference",
                    "value": value,
                },
            )
        )

    def tag(self, asset_id: Any, label: str, headers: dict[str, str]) -> Any:
        return self.client.post(
            f"/api/projects/{self.project}/tags",
            headers=headers,
            json={"asset_kind": "datatable", "asset_id": str(asset_id), "label": label},
        )

    def delete_note(self, asset_id: Any, headers: dict[str, str]) -> Any:
        return self.client.delete(
            f"/api/projects/{self.project}/notes",
            headers=headers,
            params={"asset_kind": "datatable", "asset_id": str(asset_id)},
        )


def _capture(
    client: TestClient,
    session: Session,
    scenario: fixture_scenario.Scenario,
    conversation: uuid.UUID,
    headers: dict[str, str],
) -> dict[str, Any]:
    project = str(scenario.project.id)

    def get(path: str, **params: Any) -> Any:
        return client.get(path, params=params, headers=headers)

    view: dict[str, Any] = {}
    for name, asset_id in (
        ("box", scenario.box_table_id),
        ("scouting", scenario.scouting_table_id),
    ):
        ref = {"asset_kind": "datatable", "asset_id": str(asset_id)}
        note = get(f"/api/projects/{project}/notes", **ref)
        view[f"{name}/note"] = note.json()["body"] if note.status_code == 200 else None
        fields = _ok(get(f"/api/projects/{project}/custom-fields", **ref))["values"]
        view[f"{name}/fields"] = sorted((row["field_name"], row["value"]) for row in fields)
        view[f"{name}/tags"] = sorted(
            row["label"] for row in _ok(get(f"/api/projects/{project}/tags", **ref))
        )
    view["attachments"] = (
        sorted(
            row.filename
            for row in session.exec(
                select(DocumentWorkspaceAttachment).where(
                    col(DocumentWorkspaceAttachment.project_id) == scenario.project.id
                )
            ).all()
        )
        if not headers
        else _branch_attachments(session, scenario)
    )
    logical = {str(copy): str(main) for copy, main in scenario.logical_ids.items()}
    view["bookmarks"] = sorted(
        (row["asset_kind"], logical.get(row["asset_id"], row["asset_id"]))
        for row in _ok(get("/api/users/me/bookmarks"))
    )
    view["pins"] = sorted(row["asset_id"] for row in _ok(get(f"/api/projects/{project}/pins")))
    view["engagements"] = [
        (row["name"], row["status"], [(gate["key"], gate["status"]) for gate in row["gates"]])
        for row in _ok(get("/api/admin/engagements", project_id=project))
    ]
    with project_branch_scope(scenario.branch.id if headers else None):
        view["agent_context"] = sorted(
            (row["asset_kind"], row["asset_id"])
            for row in load_agent_project_assets(
                session,
                project_id=scenario.project.id,
                tenant_id=scenario.project.tenant_id,
                conversation_id=conversation,
            )
        )
    return view


def _branch_attachments(session: Session, scenario: fixture_scenario.Scenario) -> list[str]:
    with project_branch_scope(scenario.branch.id):
        return sorted(
            row.filename
            for row in session.exec(
                select(DocumentWorkspaceAttachment).where(
                    col(DocumentWorkspaceAttachment.project_id) == scenario.project.id
                )
            ).all()
        )


def _attach(session: Session, scenario: fixture_scenario.Scenario) -> None:
    """Main has a document workspace; the branch attaches a file to it."""

    workspace = DocumentWorkspace(project_id=scenario.project.id, name="Scouting memo")
    session.add(workspace)
    session.commit()
    with project_branch_scope(scenario.branch.id):
        session.add(
            DocumentWorkspaceAttachment(
                tenant_id=scenario.project.tenant_id,
                workspace_id=workspace.id,
                project_id=scenario.project.id,
                blob_key=f"document-workspaces/{workspace.id}/depth.png",
                filename="depth.png",
                content_type="image/png",
                size_bytes=4,
            )
        )
        session.commit()


def _agent_work(session: Session, scenario: fixture_scenario.Scenario) -> uuid.UUID:
    """A chat on the branch keeps a context asset; the build plan parks its merge gate."""

    with project_branch_scope(scenario.branch.id):
        conversation = Conversation(
            tenant_id=scenario.project.tenant_id,
            project_id=scenario.project.id,
            user_id=scenario.project.owner_id,
            title="Season rebuild",
        )
        session.add(conversation)
        session.flush()
        session.add(
            AgentProjectAsset(
                tenant_id=scenario.project.tenant_id,
                project_id=scenario.project.id,
                conversation_id=conversation.id,
                asset_kind="datatable",
                asset_id=scenario.scouting_table_id,
                display_name="Scouting notes",
            )
        )
        engagement = create_engagement(
            session,
            project=scenario.project,
            name="Season rebuild",
            goal="Rebuild the season",
            actor=None,
            actor_id=None,
        )
        park_gate(
            session,
            engagement=engagement,
            gate_key="merge",
            title="Merge the season",
            gate_kind="branch_merge",
            detail="The operator merges the branch",
            actor=None,
            actor_id=None,
        )
        session.commit()
        return conversation.id


def _annotate(
    client: TestClient, session: Session, scenario: fixture_scenario.Scenario
) -> tuple[uuid.UUID, Any]:
    """Main's annotations, then the branch's; the conversation and the branch's tag reply."""

    branch = scenario.headers
    box, scouting = scenario.box_table_id, scenario.scouting_table_id
    annotate = Annotator(client, scenario)
    _ok(
        client.post(
            "/api/admin/asset-custom-fields",
            json={"asset_kind": "datatable", "field_name": "conference", "field_type": "text"},
        )
    )
    annotate.note(box, "Main note", {})
    annotate.field(box, "Big Ten", {})
    _ok(annotate.tag(box, "core", {}))

    annotate.note(box, "Branch note", branch)
    annotate.field(box, "Big Ten West", branch)
    inherited_tag = annotate.tag(box, "core", branch)
    _ok(annotate.tag(box, "scouted", branch))
    annotate.note(scouting, "Scouting", branch)
    _ok(annotate.tag(scouting, "new", branch))
    _ok(
        client.post(
            f"/api/projects/{scenario.project.id}/pins",
            headers=branch,
            json={"asset_kind": "datatable", "asset_id": str(scouting)},
        )
    )
    for kind, asset_id in (
        ("datatable", scouting),
        ("entity", scenario.edited_team_copy_id),
    ):
        _ok(client.put(f"/api/users/me/bookmarks/{kind}/{asset_id}", headers=branch))
    conversation = _agent_work(session, scenario)
    _attach(session, scenario)
    session.expire_all()
    commit_everything(session, scenario.branch)
    return conversation, inherited_tag


@pytest.mark.parametrize("merge_path", MERGE_PATHS)
def test_annotations_made_on_the_branch_are_mains(
    admin_client: TestClient,
    db_session: Session,
    branch_built: fixture_scenario.Scenario,
    monkeypatch: pytest.MonkeyPatch,
    merge_path: str,
    subtests: Any,
) -> None:
    scenario = branch_built
    branch = scenario.headers
    box, scouting = scenario.box_table_id, scenario.scouting_table_id
    annotate = Annotator(admin_client, scenario)
    conversation, inherited_tag = _annotate(admin_client, db_session, scenario)

    with subtests.test(msg="the branch reads and writes its own rows over Main's"):
        assert inherited_tag.status_code == 409, inherited_tag.text
        assert _ok(annotate.delete_note(box, branch)) is None
        refused = annotate.delete_note(box, branch)
        assert refused.status_code == 409, refused.text
        annotate.note(box, "Branch note", branch)
        db_session.expire_all()

    branch_view = _capture(admin_client, db_session, scenario, conversation, branch)
    with subtests.test(msg="the branch view holds the annotations"):
        assert branch_view == {
            "box/note": "Branch note",
            "box/fields": [("conference", "Big Ten West")],
            "box/tags": ["core", "scouted"],
            "scouting/note": "Scouting",
            "scouting/fields": [],
            "scouting/tags": ["new"],
            "attachments": ["depth.png"],
            "bookmarks": sorted(
                [("datatable", str(scouting)), ("entity", str(scenario.teams["Ducks"]))]
            ),
            "pins": [str(scouting)],
            "engagements": [("Season rebuild", "active", [("merge", "open")])],
            "agent_context": [("datatable", str(scouting))],
        }

    merge_via(merge_path, admin_client, db_session, scenario, monkeypatch)
    main_view = _capture(admin_client, db_session, scenario, conversation, {})
    with subtests.test(msg="Main reads what the branch read, the merge gate cleared"):
        assert main_view == {
            **branch_view,
            "engagements": [("Season rebuild", "active", [("merge", "cleared")])],
        }


def test_the_repair_keeps_what_main_changed_after_the_merge(
    admin_client: TestClient,
    db_session: Session,
    branch_built: fixture_scenario.Scenario,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    subtests: Any,
) -> None:
    """A member merged before annotations merged, then edited on Main, is repaired.

    Main's value from before the merge loses to the branch's, as in a merge
    (the field value, logged in full); a note Main edited after the merge is
    newer than the branch's and keeps its key, and so does a tag Main added
    since (both logged as ``main_kept``, the branch's rows left behind).
    """

    scenario = branch_built
    box = scenario.box_table_id
    annotate = Annotator(admin_client, scenario)
    conversation, _ = _annotate(admin_client, db_session, scenario)
    with monkeypatch.context() as old_merge:
        old_merge.setattr(merge_layered, "promote_resolution_history", lambda *_a, **_k: {})
        old_merge.setattr(merge_layered, "promote_annotations", lambda *_a, **_k: {})
        fixture_scenario.merge(admin_client, db_session, scenario)
    annotate.note(box, "Main note, edited after the merge", {})
    _ok(annotate.tag(box, "scouted", {}))
    db_session.expire_all()

    log_path = tmp_path / "repair.jsonl"
    with log_path.open("a", encoding="utf-8") as log:
        summary = repair.run_repair(
            db_session, scenario.branch.id, batch_size=1, apply=True, log=log, out=io.StringIO()
        )
    db_session.expire_all()
    logged = [json.loads(line) for line in log_path.read_text().splitlines()]
    view = _capture(admin_client, db_session, scenario, conversation, {})

    with subtests.test(msg="Main's edits since the merge keep their key"):
        assert view["box/note"] == "Main note, edited after the merge"
        assert view["box/tags"] == ["core", "scouted"]
        assert summary["conflicts"]["asset_notes.main_kept"] == 1
        assert summary["conflicts"]["asset_tags.main_kept"] == 1
        kept = {row["table"] for row in logged if row["kind"] == "main_kept"}
        assert kept == {"asset_notes", "asset_tags"}
    with subtests.test(msg="a Main value from before the merge is replaced and logged in full"):
        assert view["box/fields"] == [("conference", "Big Ten West")]
        replaced = [row for row in logged if row["kind"] == "replaced_main_row"]
        assert [(row["table"], row["row"]["value"]) for row in replaced] == [
            ("asset_custom_field_values", "Big Ten")
        ]
    with subtests.test(msg="the rest reached Main; nothing is left for the purge guard"):
        assert view["scouting/note"] == "Scouting"
        assert view["pins"] == [str(scenario.scouting_table_id)]
        assert summary["pending"] == {}
        with operator_role(db_session):
            left = labelled_counts(db_session, scenario.branch.id)
        assert left == {"asset_notes": 1, "asset_tags": 1}
