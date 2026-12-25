# Guided setup and decision cards

Every project has a setup checklist and a goal. Any agent working on the
project, whether it is Lodge's built-in agent, a coding agent with an API key,
or a chat assistant connected over MCP, reads the same goal and asks the
person questions the same way: by posting a decision card that the person
answers in Lodge.

## Read the setup state

`GET /api/projects/{project_id}/setup` (scope `read:input_requests`) returns the
checklist as the caller sees it:

| Field | Meaning |
| --- | --- |
| `goal` | What the project is for, in the person's words. `null` until set. |
| `agent_choice` | The project's recorded preference: `built_in`, `coding_agent`, `chat_assistant`, or `null`. It does not complete the `agent` step. |
| `agent_connections` | Every kind of AI the caller has connected to this project (see below). Empty when the caller has connected none. |
| `steps` | Five steps in order: `goal`, `agent`, `data`, `first_app`, `team`. Each has `status` (`todo` or `done`) and an optional `detail`. |
| `complete` | `true` when every checklist step is done; it does not verify app readiness or refresh. |
| `data_map_ready` | `true` once the project's Data Map has at least one kind of item. It is not a step: it unlocks after data is added and organized. |
| `plan_tier`, `seats_used`, `seats_limit` | The plan and the seat cap that binds first. `seats_limit` is `null` when there is no cap. |
| `signup_goal` | What the person wrote when they signed up, when the project came from self-serve signup. |
| `pending_input_requests` | How many decision cards are waiting for an answer. |
| `engagement_id` | The project's active engagement plan, once a goal is set. |

Steps are derived from what exists, never ticked by hand: `data` is done when
the project has an active connection or a document, file or table in the Library that
is not archived or deleted, `first_app` when it has an app that is not archived, and `team` when it has at
least two members, counting the owner.

The `agent` step is the only per-person step. It is done when the caller has
connected an AI of their own, so a teammate who connected Claude does not
complete it for anyone else. Its `detail` names one of the caller's connections,
the project's `agent_choice` when the caller has that one. The kinds are:

| Kind | The caller has |
| --- | --- |
| `chat_assistant` | A live connection through Lodge's MCP sign-in (Claude.ai, ChatGPT, or another MCP client), approved for this project or for the whole organization. A connection that was revoked, whose sign-in was never completed, or whose 30-day refresh has lapsed does not count. |
| `coding_agent` | An API key they created for themselves that names this project and is not revoked or expired. Keys without a project list do not count. |
| `built_in` | A conversation with Lodge's built-in agent in this project in which they wrote at least one message. |

`PUT /api/projects/{project_id}/setup/goal` with `{"goal": "..."}` (1 to 4000
characters) starts the engagement plan or changes its goal, and records the goal
in the plan's intake notes. `PUT /api/projects/{project_id}/setup/agent` with
`{"agent_choice": "coding_agent"}` records the project's preferred AI and answers
`409` until a goal exists. It does not mark the `agent` step done for anyone. Both need `write:input_requests` and the project's
`agent.engagement.manage` capability (project admins hold it).

## Ask the person a question

Post a decision card instead of guessing when a choice belongs to the person:

```http
POST /api/projects/{project_id}/input-requests
Authorization: Bearer exk_...

{
  "kind": "choose",
  "title": "Which sheet holds the orders?",
  "body": "Two sheets have order-like columns.",
  "options": [
    {"value": "orders_2026", "label": "Orders 2026"},
    {"value": "orders_archive", "label": "Orders archive"}
  ],
  "default_value": "orders_2026"
}
```

| `kind` | Use it to | Notes |
| --- | --- | --- |
| `choose` | Pick one option | Two or more `options` with unique values. `default_value` must be one of them. |
| `confirm` | Check something you inferred, such as a column mapping | Put sample rows in `payload.examples` (a list of flat objects). |
| `free_text` | Get context you cannot infer | |
| `invite` | Add a teammate | Prefill `payload.email` and `payload.role` (`member` or `admin`). |

For a connection, share a link to the project research page with `agent=closed` and `page` set
to the URL-encoded `/projects/{project_id}/connections?type={connector_type}`. MCP clients can call `get_connection_link` to generate it.
The person signs in and connects through the project Connections page. Inspect
the resulting connection and verify the access needed for the work, including
unattended access for scheduled imports. Never ask for credentials in chat or
in a `free_text` card. New connection decision cards are no longer accepted;
existing cards can still be answered or dismissed.

Posting a card needs `write:input_requests` and the project's `agent.tool.write`
capability (editors and admins hold it). Reading cards needs `agent.use`.

The person gets an in-app notification and answers the card in Lodge. Poll
`GET /api/projects/{project_id}/input-requests/{request_id}` until `status` is
`answered` (read `answer`) or `dismissed`, or list the open ones with
`GET /api/projects/{project_id}/input-requests?status=pending`. Both need
`read:input_requests`.

Answers have one shape per kind: `choose` gives an option value, `confirm`
gives `true` or `false`, `free_text` gives text, `invite` gives
`{"email", "role"}` once that person is a project member, and `connect` gives
`{"connected": true, "connector_type": "...", "connector_id": "..."}` once the specific connection is active and both the person answering and the requesting user have permission to use it. When requested, unattended use must also be allowed. A successful answer does not verify that the provider can be reached.

Only a person signed in to Lodge can answer or dismiss a card. API keys,
including keys minted for MCP clients, receive `403` on those routes.

## Live work progress over MCP

An assistant can call `watch_lodge_work` with a project ID and the exact IDs of
its import, pipeline, mapping, and resolution runs. Compatible MCP clients show
a live view; all clients receive the full status data as text. Reads use the
connection's existing scopes and project access. The view does not continue the
assistant's work or establish app readiness; the assistant must inspect the
results and finish the requested workflow.

## The built-in agent

Lodge's own agent uses the `ask_user` tool, which posts the same card. With an
active goal the agent parks until the person answers and resumes with the
answer. In a short conversation it waits up to a few minutes, then says the card
is still open and picks it back up later by its id.

An assistant can call `get_app_preview_link` with the project, app, and optional test branch to give the person a direct authenticated link. The connection needs app-read access and, for a test version, project-read access. The viewer needs app-read and branch-read access. The test version is labeled and remains separate from publication.
