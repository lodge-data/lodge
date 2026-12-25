"""Stage the course lessons' scenes in the course world.

Runs after ``seed_world.py`` against the running local stack. Every scene is
made the way a reader would make it: people act through Lodge's public API
with their own sign-in, and Maya's AI acts through the MCP endpoint with the
key Setup issues. So every permission check, approval gate and audit record
in the screenshots is real.

Scenes, by lesson:
  2   a project goal, the "Setup agent" key, an OAuth client for the consent
      screen, and a decision card the AI posted
  5   Theo's branch "Reroute El Paso shipments" with one committed and one
      uncommitted change
  7   an action that needs approval, a proposed run waiting for it, an
      automation (disarmed) and a pipeline
  10  an access change the AI drafted, waiting for a person to approve it

It adds the ids the shots navigate to into ``.world.json``. The key's
plaintext is used in memory only and never written or printed.

Usage (from the repository root, with the stack's ports in the environment):
  python docs-site/screenshots/stage_scenes.py --api http://127.0.0.1:8410
"""

from __future__ import annotations

import argparse
import http.cookiejar
import json
import time
import urllib.error
import urllib.request
from typing import Any
from urllib.parse import urlencode

from world_file import read_world, require_local, write_world

POLL_SECONDS = 1.0
POLL_LIMIT_SECONDS = 180.0

# The scopes Setup's "Create key and instructions" grants: the Agent operator
# preset (frontend/src/modules/admin/apiKeyScopePresets.ts OPERATOR_SCOPES),
# narrowed to what the server offers, as frontend/src/modules/setup/agentKey.ts does.
OPERATOR_SCOPES = (
    "read:projects",
    "read:documents",
    "read:entities",
    "read:apps",
    "read:resolution",
    "read:connectors",
    "read:pipelines",
    "read:models",
    "read:input_requests",
    "read:access",
    "write:projects",
    "write:branches",
    "write:documents",
    "write:entities",
    "write:apps",
    "write:resolution",
    "write:connectors",
    "write:pipelines",
    "write:models",
    "write:input_requests",
    "write:access",
)
SETUP_KEY_LIFETIME_DAYS = 30
SETUP_KEY_RATE_LIMIT = 600
GOAL = "Cut late deliveries to the Austin and Detroit plants in half this quarter."
# The redirect a desktop AI client registers. Nothing listens there: the
# consent shot stops before Approve.
OAUTH_REDIRECT_URI = "http://127.0.0.1:33418/callback"
BRANCH_NAME = "Reroute El Paso shipments"


class StageError(RuntimeError):
    pass


class Client:
    """One caller: a signed-in person (cookies) or an API key (Bearer)."""

    def __init__(self, base: str, *, bearer: str | None = None) -> None:
        self.base = base.rstrip("/")
        self.bearer = bearer
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar())
        )

    def call(
        self,
        method: str,
        path: str,
        body: Any = None,
        *,
        query: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        expect: tuple[int, ...] = (200, 201, 202),
    ) -> Any:
        url = f"{self.base}{path}"
        if query:
            url = f"{url}?{urlencode(query)}"
        data = None if body is None else json.dumps(body).encode()
        request = urllib.request.Request(url, data=data, method=method)
        request.add_header("Accept", "application/json")
        if data is not None:
            request.add_header("Content-Type", "application/json")
        if self.bearer:
            request.add_header("Authorization", f"Bearer {self.bearer}")
        for name, value in (headers or {}).items():
            request.add_header(name, value)
        try:
            with self.opener.open(request, timeout=120) as response:
                status, raw = response.status, response.read()
        except urllib.error.HTTPError as error:
            status, raw = error.code, error.read()
        if status not in expect:
            raise StageError(
                f"{method} {path} returned HTTP {status}: {raw[:2000].decode(errors='replace')}"
            )
        return json.loads(raw) if raw else None


def _person(base: str, persona: dict[str, str]) -> Client:
    client = Client(base)
    client.call(
        "POST", "/api/auth/login", {"email": persona["email"], "password": persona["password"]}
    )
    return client


def _mcp(ai: Client, tool: str, arguments: dict[str, Any]) -> Any:
    """Call one MCP tool the way a connected assistant does, and return its result."""

    reply = ai.call(
        "POST",
        "/api/mcp",
        {
            "jsonrpc": "2.0",
            "id": tool,
            "method": "tools/call",
            "params": {"name": tool, "arguments": arguments},
        },
    )
    if "error" in reply:
        raise StageError(f"MCP {tool} failed: {reply['error']}")
    result = reply["result"]
    text = "".join(
        part.get("text", "") for part in result.get("content", []) if part.get("type") == "text"
    )
    if result.get("isError"):
        raise StageError(f"MCP {tool} returned an error: {text[:2000]}")
    structured = result.get("structuredContent")
    if structured is not None:
        return structured
    return json.loads(text)


def _wait(description: str, probe) -> Any:
    deadline = time.monotonic() + POLL_LIMIT_SECONDS
    while True:
        value = probe()
        if value is not None:
            return value
        if time.monotonic() > deadline:
            raise StageError(f"Timed out waiting for {description}")
        time.sleep(POLL_SECONDS)


def _entities(person: Client, project_id: str) -> dict[str, str]:
    """Every record by name. include_all also lists work kinds such as delivery exceptions."""

    rows = person.call(
        "GET",
        "/api/ontology/entities",
        query={"project_id": project_id, "include_all": "true", "limit": 100},
    )
    return {row["canonical_name"]: row["id"] for row in rows}


def _tables(person: Client, project_id: str) -> dict[str, str]:
    rows = person.call("GET", "/api/tables", query={"project_id": project_id})
    items = rows["items"] if isinstance(rows, dict) else rows
    return {row["display_name"]: row["id"] for row in items}


def stage_setup(owner: Client, world: dict[str, Any]) -> Client:
    """Lesson 2: the goal, the Setup key, the AI's first decision card."""

    project_id = world["projectId"]
    owner.call("PUT", f"/api/projects/{project_id}/setup/goal", {"goal": GOAL})
    offered = {scope["name"] for scope in owner.call("GET", "/api/api-keys/scopes")}
    issued = owner.call(
        "POST",
        "/api/api-keys",
        {
            "name": "Setup agent: Supply operations",
            "scopes": [scope for scope in OPERATOR_SCOPES if scope in offered],
            "project_ids": [project_id],
            "expires_in_days": SETUP_KEY_LIFETIME_DAYS,
            "rate_limit_per_minute": SETUP_KEY_RATE_LIMIT,
        },
    )
    ai = Client(owner.base, bearer=issued["plaintext"])
    card = _mcp(
        ai,
        "create_input_request",
        {
            "project_id": project_id,
            "body": {
                "kind": "choose",
                "title": "Which delivery exceptions should I watch first?",
                "body": (
                    "I can alert you as soon as a delivery exception stalls. Pick where to start."
                ),
                "options": [
                    {
                        "value": "critical",
                        "label": "Critical only",
                        "description": "EXC-1042 and EXC-1064 today.",
                    },
                    {
                        "value": "critical_high",
                        "label": "Critical and high",
                        "description": "Four exceptions today.",
                    },
                    {"value": "all", "label": "Every open exception"},
                ],
            },
        },
    )
    world["inputRequestId"] = card["id"]
    client = owner.call(
        "POST",
        "/api/oauth/register",
        {
            "client_name": "Claude",
            "redirect_uris": [OAUTH_REDIRECT_URI],
            "token_endpoint_auth_method": "none",
        },
    )
    world["oauthClient"] = {"clientId": client["client_id"], "redirectUri": OAUTH_REDIRECT_URI}
    return ai


# Materialization runs that ended cleanly. A run in any other end state stops
# the staging, because the lessons would show a half-built world.
DONE_RUNS = frozenset({"completed", "completed_with_errors"})
FAILED_RUNS = frozenset({"failed", "cancelled", "blocked"})


def _wait_for_materialization(owner: Client, project_id: str) -> None:
    """Waits until every table-to-record build has finished, so the branch
    forks records the starter has fully built. A rebuild that starts after the
    branch point rewrites the same links with a new run stamp, and Check &
    merge accepts that."""

    def finished() -> bool | None:
        runs = owner.call(
            "GET", f"/api/projects/{project_id}/ontology/tabular/materialization-runs"
        )
        failed = [run for run in runs if run["status"] in FAILED_RUNS]
        if failed:
            raise StageError(f"A materialization run ended {failed[0]['status']}: {failed[0]}")
        return True if runs and all(run["status"] in DONE_RUNS for run in runs) else None

    _wait("the starter's materialization", finished)


def stage_branch(owner: Client, editor: Client, world: dict[str, Any]) -> None:
    """Lesson 5: Theo's branch, one change committed and one still open."""

    project_id = world["projectId"]
    _wait_for_materialization(owner, project_id)
    exceptions = world["entityIds"]
    branch = editor.call(
        "POST",
        "/api/admin/pipelines/branches",
        {
            "project_id": project_id,
            "name": BRANCH_NAME,
            "description": (
                "Give the El Paso recovery a named owner before anything changes on Main."
            ),
        },
    )
    on_branch = {"X-Lodge-Branch-Id": branch["id"]}
    # Editing a record on a branch also brings its links onto the branch, so
    # the first edit is staged and committed whole before the second is made.
    _assign_owner(editor, exceptions["EXC-1042 · Battery housing"], on_branch)
    editor.call(
        "POST",
        f"/api/admin/pipelines/branches/{branch['id']}/changes/stage",
        {"staged": True, "all_matching": True},
    )
    commit = editor.call(
        "POST",
        f"/api/admin/pipelines/branches/{branch['id']}/commits",
        {"message": "Assign the El Paso recovery to Theo Park"},
    )
    run_id = commit.get("run_id") or (commit.get("run") or {}).get("id")
    if run_id:
        _wait("the branch commit", lambda: _finished_branch_run(editor, run_id))
    _assign_owner(editor, exceptions["EXC-1064 · Thermal shield"], on_branch)


def _assign_owner(editor: Client, entity_id: str, on_branch: dict[str, str]) -> None:
    editor.call(
        "PATCH",
        f"/api/ontology/entities/{entity_id}/profile",
        {"properties": {"owner": "Theo Park"}, "corrects": ["owner"]},
        headers=on_branch,
    )


def _finished_branch_run(person: Client, run_id: str) -> dict[str, Any] | None:
    run = person.call("GET", f"/api/admin/pipelines/branch-runs/{run_id}")
    if run["status"] in {"failed", "cancelled"}:
        raise StageError(f"Branch run {run_id} ended {run['status']}: {run}")
    return run if run["status"] == "succeeded" else None


def stage_automation(owner: Client, editor: Client, world: dict[str, Any]) -> None:
    """Lesson 7: an action that needs approval, a run waiting for it, and a disarmed automation."""

    project_id = world["projectId"]
    action = owner.call(
        "POST",
        "/api/ontology/operation-types",
        {
            "project_id": project_id,
            "name": "expedite_air_freight",
            "display_name": "Expedite by air freight",
            "description": (
                "Book air freight for the stalled part. It costs "
                "money, so a second person approves it."
            ),
            "target_entity_type": "delivery_exception",
            "allowed_source_states": ["new"],
            "resulting_state": "investigating",
            "approval_policy": {"requires_approval": True, "allow_auto_execute": False},
            "side_effect_kind": "ontology_write",
            "execution_adapter": "noop",
            "effect_schema": {
                "version": 1,
                "effects": [
                    {
                        "kind": "update_target_properties",
                        "properties": {
                            "owner": "Air freight desk",
                            "latest_note": (
                                "Air freight requested. Waiting for the carrier to confirm."
                            ),
                        },
                    }
                ],
            },
        },
    )
    run = editor.call(
        "POST",
        "/api/ontology/operation-runs",
        {
            "operation_type_id": action["id"],
            "target_entity_id": world["entityIds"]["EXC-1064 · Thermal shield"],
            "parameters": {},
        },
        query={"project_id": project_id},
    )
    if run["status"] != "pending_approval":
        raise StageError(f"The expedite run should wait for approval, but it is {run['status']}")
    owner.call(
        "POST",
        "/api/ontology/operational-rules",
        {
            "project_id": project_id,
            "name": "Expedite exceptions stuck for a day",
            "description": (
                "Propose air freight when a delivery exception has needed review for 24 hours."
            ),
            "entity_type": "delivery_exception",
            "trigger_kind": "state_dwell",
            "trigger_config": {"state": "new", "threshold_seconds": 86_400},
            "operation_type_id": action["id"],
            "effect_kind": "propose_operation",
        },
    )


def stage_pipeline(owner: Client, world: dict[str, Any]) -> None:
    """Lesson 7: a pipeline that finds open exceptions and sends a digest in Lodge."""

    project_id = world["projectId"]
    pipeline = owner.call(
        "POST",
        "/api/admin/pipelines/definitions",
        {
            "project_id": project_id,
            "name": "Morning exception digest",
            "description": "Every open delivery exception, sent to the team in Lodge each morning.",
            "workspace_kind": "workflow_automation",
            "nodes": [
                {
                    "node_key": "open_exceptions",
                    "node_type": "ontology_query",
                    "display_name": "Find open delivery exceptions",
                    "config": {"entity_type": "delivery_exception"},
                    "position": {"x": 0, "y": 0},
                },
                {
                    "node_key": "team_digest",
                    "node_type": "notification",
                    "display_name": "Send the digest in Lodge",
                    "config": {"upstream_node_key": "open_exceptions", "destination": "in_app"},
                    "dependencies": [{"node_key": "open_exceptions"}],
                    "position": {"x": 320, "y": 0},
                },
            ],
        },
    )
    world["pipelineId"] = pipeline["id"]


def stage_access_change(ai: Client, world: dict[str, Any]) -> str:
    """Lesson 10: Maya asked her AI to let Rosa edit. The AI drafts, a person approves.

    Returns Rosa's user id, for the persona saved next.
    """

    project_id = world["projectId"]
    setup = _mcp(ai, "get_access_setup", {"project_id": project_id})
    editor_role = next((role for role in setup["roles"] if role.get("key") == "editor"), None)
    rosa = next(
        (
            member
            for member in setup["members"]
            if member.get("email") == world["personas"]["viewer"]["email"]
        ),
        None,
    )
    if editor_role is None or rosa is None:
        raise StageError(
            f"Access setup has no editor role or no Rosa Diaz: roles={setup.get('roles')}"
        )
    _mcp(
        ai,
        "draft_access_change",
        {
            "project_id": project_id,
            "body": {
                "title": "Let Rosa Diaz edit Supply operations",
                "summary": (
                    "Rosa runs the Austin plant and needs to update delivery exceptions herself."
                ),
                "operations": [
                    {
                        "op": "set_member_role",
                        "user_id": rosa["user_id"],
                        "role_id": editor_role["id"],
                    }
                ],
            },
        },
    )
    return rosa["user_id"]


def stage_persona(owner: Client, world: dict[str, Any], rosa_user_id: str) -> None:
    """Lesson 10: Maya saves Rosa as a persona so she can see the project as Rosa does."""

    owner.call(
        "POST",
        f"/api/admin/access/projects/{world['projectId']}/personas",
        {
            "name": "Rosa Diaz, Austin plant",
            "subject": {"kind": "user", "subject_id": rosa_user_id},
        },
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--api", required=True, help="Local Lodge API origin, for example http://127.0.0.1:8410"
    )
    args = parser.parse_args()
    require_local(args.api, "stage course scenes")
    world = read_world()
    owner = _person(args.api, world["personas"]["owner"])
    editor = _person(args.api, world["personas"]["editor"])
    world["entityIds"] = _entities(owner, world["projectId"])
    world["tableIds"] = _tables(owner, world["projectId"])

    ai = stage_setup(owner, world)
    stage_branch(owner, editor, world)
    stage_automation(owner, editor, world)
    stage_pipeline(owner, world)
    rosa_user_id = stage_access_change(ai, world)
    stage_persona(owner, world, rosa_user_id)
    write_world(world)
    print("Course scenes staged.")


if __name__ == "__main__":
    main()
