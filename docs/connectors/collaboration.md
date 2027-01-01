# Jira Cloud, Asana, and Slack

These read-only connectors import project work and discussions as governed
DataTables for Lodge's analysis, mappings, and pipeline tools. Select the source
from **Add connector**, enter its credentials, choose projects or channels,
check the connection, and preview before syncing. Credentials use the normal
encrypted connector store. These sources accept provider-provisioned tokens;
they do not require a Lodge-hosted OAuth app.

## Jira Cloud

Choose **Jira Cloud** (`jira`). Set `site_url` to an HTTPS site origin such as
`https://company.atlassian.net`, and `project_keys` to its project keys. Supply
an Atlassian account email and an **unscoped API token**. Scoped tokens requiring
Atlassian's `api.atlassian.com/ex/jira` gateway and Jira Data Center deployments
are not supported by this site-origin connector.

The account needs Browse Projects and the relevant issue/comment visibility
permissions. The reader verifies every selected project, uses enhanced
`/rest/api/3/search/jql`, requests all issue fields, and separately paginates
each issue's comments. Jira applies account permissions to all reads.

The **Jira Cloud issues** table uses provider issue ID as its key. It retains
issue keys, fields (including rich-text structures, custom fields, relationships,
and attachment references returned by search), and complete visible comments
in `lodge_comments`. Changelog, worklogs, and attachment binaries are not fetched.

## Asana

Choose **Asana** (`asana`), enter a personal access token in `access_token`, and
set `project_ids` to numeric project GIDs from Asana. The token must be able to
read those projects, tasks, subtasks, and stories. For scoped tokens, relevant
permissions include `projects:read`, `tasks:read`, and `stories:read`.

The **Asana tasks** table uses task `gid` as its key. The connector reads
completed and incomplete project tasks, traverses subtasks, and paginates task
stories. Tasks shared by selected projects appear once. Default task-detail
fields returned by Asana are retained. Story text, HTML text, author, creation
time, type, and subtype are requested explicitly and stored in `lodge_stories`.
This is task/discussion ingestion, not an export of every optional Asana field
or portfolio. Attachment binaries are not fetched.

On a large board a task is read minutes after it is listed. A task deleted in
Asana in between is skipped, and the sync finishes with the note "N Asana tasks
were deleted while Lodge read the board", naming their task IDs. A selected
project the token can no longer open (deleted, or the token's owner left it)
fails the sync with a message naming that project ID and how to fix access.
Run health shows it as "Something this connection reads was moved, deleted, or
is no longer shared."

The **Asana users** table has one row per person in the selected projects'
workspaces, keyed by user `gid`. Each row says who does what:

| Column | Holds |
| --- | --- |
| `teams` | Each team the person belongs to, as `{gid, name, role}`. `role` is `admin`, `guest`, `limited` (limited access), or `member`; admin outranks guest, and guest outranks limited. |
| `team_gids` | The same teams' IDs. |
| `boards` | Names of the selected projects the person is a member of. |
| `board_gids` | The same projects' IDs. |

Every sync rewrites these columns, so a membership removed in Asana disappears
from the row. The **Asana teams** table lists the workspace's teams (`gid`,
`name`, `description`, `permalink_url`, and the workspace in
`lodge_workspace_gid`). Only Asana organizations have teams; a plain workspace
leaves both empty.

Signing in with Asana asks for `workspaces:read`, `projects:read`, `tasks:read`,
`users:read`, `teams:read`, and `team_memberships:read`, plus `tasks:write` and
`stories:write` when changes are allowed. A login approved before Lodge asked
for the team scopes still syncs tasks, users, and boards. Its team columns stay
empty, and the connection shows the note "Reconnect Asana to see teams and team
roles." until someone signs in again. The note clears on the next sync that
reads teams.

### Writing to Asana

An Asana connection can also create and update tasks and comment on them, through
**Write to a connected app** (an object action or a pipeline step). Writes use the
same token, which must be allowed to write the target projects (for scoped tokens,
`tasks:write` and `stories:write`). Grant the connection the write actions it may
use: `asana.Task.create`, `asana.Task.update`, `asana.Story.create`.

| Record | Operation | Fields |
|---|---|---|
| Task (Asana task) | create | `name` (required), `notes`, `assignee` (user ID, email, or `me`), `due_on` (`YYYY-MM-DD`), `projects` (project IDs), `workspace` (when the task is in no project), `custom_fields` (custom field ID = value) |
| Task | update | `task` (required) plus any of the create fields except `workspace`, and optional `modified_at` |
| Story (Asana task comment) | create | `task`, `text` |

A confirmed task write returns `gid`, `permalink_url`, and `modified_at`, which an
action can map to its own inputs. A comment returns `gid`. Each request (one action
run, one pipeline delivery) creates its own task or comment, so a rule that fires
on every status change opens one task per change. An update listing `projects`
also adds the task to any of those projects it is not in yet.

To keep a reviewed update from overwriting a later edit, include the `modified_at`
Asana reported when the change was reviewed. Lodge reads the task first and
refuses the update when Asana reports a different value. Asana has no
compare-and-set, so an edit made in the moment between that read and the write
is not detected.

## Slack

Choose **Slack** (`slack`), enter a user or bot OAuth token in `access_token`,
set `workspace_id` to the T… workspace ID from the Slack client URL, and set
`channel_ids` to explicit public/private channel IDs (`C…` or `G…`). Every scan
checks the token's workspace before reading channels.
The token needs `channels:history` for public channels and `groups:history` for
private channels, with access to every selected channel. Use a user token if
the app/workspace refuses bot access to channel threads. DM and group-DM reads
are outside this channel connector's scope.

The **Slack messages** table uses `lodge_channel_id`, `ts` as its compound key.
Timestamps remain strings to preserve exact identity precision. History and
thread replies are cursor-paginated. Replies also appearing as channel broadcasts
are deduplicated. Returned text, blocks, file references, edits, reactions, and
other response fields are retained. File binaries and directory profiles are
not downloaded. Slack retention and token permissions determine available data.

The reader requests 15 messages per page to support Slack's restricted
non-Marketplace app rate limits. Large archives can take substantial time.
Throttling is surfaced as progress and retried with cancellable waits; repeated
throttling enters the normal worker retry flow. Internal customer apps and
Marketplace-approved apps have different provider limits.

### Sending Slack messages

A Slack connection whose token is the Slack app's **bot token** (`xoxb-`) can also
send and edit messages. A user token (`xoxp-`) keeps reading but cannot write. Give
the Slack app these bot scopes, then reinstall it to the workspace:

| Scope | Used for |
|---|---|
| `chat:write` | Post and edit messages |
| `im:write`, `mpim:write` | Open a direct message, or a group DM when someone is copied |
| `users:read`, `users:read.email` | Find a person by their email, and match who clicked |
| `commands` | The `/lodge` command |
| `channels:history`, `groups:history` | Read selected channels (the table above) |

Invite the app to every channel it posts in. Grant the connection
`slack.Message.create` and, to edit, `slack.Message.update`.

| Record | Operation | Fields |
|---|---|---|
| Message (Slack message) | create | `text` (required), and either `channel` (channel ID) or `user` (Slack user ID or email), plus optional `thread_ts` to reply in a thread, `copy` (user IDs or emails to @mention), and `buttons` |
| Message | update | `channel`, `ts`, `text` (required), optional `copy` |

A message to a person with `copy` goes to a group DM with the person, everyone
copied, and the app, so the mention reaches them. In a channel, copied people are
@mentioned and must be in the channel to see it. An update edits only messages this
connection posted. A confirmed write returns `channel` and `ts`. Each request
posts its own message, and every message carries the Lodge receipt id in its Slack
message metadata. Text over Slack's 40,000-character limit is refused, not cut.

#### Buttons and forms on a message

`buttons` adds up to five buttons to a message an object action sends. Each one runs
another Lodge action, so someone can finish, pass on, or answer something without
opening Lodge:

```json
{"user": "{{owner_email}}", "text": "{{task}}",
 "buttons": [
   {"label": "Done", "action": "end_task", "record": "{{task_id}}",
    "ask": [{"name": "note", "label": "What happened?"}]},
   {"label": "Pass on", "action": "pass_task", "record": "{{task_id}}",
    "ask": [{"name": "owner_ids", "label": "Pass to", "choose": "staff_member"}]},
   {"label": "Reply", "action": "reply_to_task", "record": "{{task_id}}",
    "ask": [{"name": "note", "label": "Reply"}], "keep": true}
 ]}
```

| Key | Meaning |
|---|---|
| `label` | The button's text, up to 24 characters |
| `action`, `record` | The name of the action, and the ID of the record it runs on |
| `values` | Inputs already known |
| `ask` | Inputs to ask for in a short form: `name`, and optionally `label`, `optional`, and `choose`, a record type to pick from. Without `ask` the click runs the action |
| `keep` | Leave the buttons on the message afterwards. Otherwise the message shows who did it and the buttons go |

The form is built from the action's own inputs: text, a date, a number, yes or no, a
listed choice, or records of a type, searched by name when there are over 100. The run takes only what the button asks for.

**Who a click counts as.** Lodge matches the person by the email Slack has confirmed for
them, in the workspace this connection is signed in to. They must be an active member of
the project's organization. The action then runs as them, with their own access in Lodge
and never as an administrator, on the branch the message was sent from, and it is recorded
like any other run. Anyone who controls a person's Slack account can press the buttons that
person can. Someone Lodge cannot match, or who may not run the action, is told so in Slack
and nothing changes.

To turn this on, open **Interactivity & Shortcuts** in the Slack app and set both the
**Request URL** and the **Options Load URL** to
`https://<your Lodge address>/api/connectors/slack/interactions`. Save the app's signing
secret with its client ID and secret in Lodge. Lodge refuses any request without a valid
Slack signature from the last five minutes. The Options Load URL is what lets a form search
more than 100 records as someone types.

#### Forms under `/lodge`

Someone types `/lodge` in any channel or direct message. Only they see the list of forms
they can use. A form asks which record it is about and for the action's inputs, then runs
the action as them, by the same rules as a click. If Lodge refuses it, the form comes back
with their answers and the reason.

To turn it on, open **Slash Commands** in the Slack app, create `/lodge` with the same
address as its Request URL, then reconnect Slack in Lodge so the workspace gets the command.
The connection must allow sending messages, and it must be on Main.

To offer an action, turn on **Show in Slack** where you edit its inputs. That form asks for
every input Slack can show. To choose what it asks for, set `x-slack-form` in the action's
input schema:

```json
"x-slack-form": {
  "label": "Log a visit",
  "record_label": "Home",
  "ask": [
    {"name": "channel"},
    {"name": "summary", "label": "What happened?"},
    {"name": "visited_on"},
    {"name": "owner_ids", "label": "Responsible", "choose": "staff_member", "optional": true}
  ],
  "values": {"title": "{{channel}} with {{record}}", "visited_on": "{{today}}"}
}
```

| Key | Meaning |
|---|---|
| `label` | The form's name in the list, up to 24 characters. Without it, the action's name |
| `record_label` | What to call the record the action runs on |
| `ask` | Up to ten inputs, as for a button |
| `values` | Inputs already known. `{{today}}` is the date where the person is, `{{record}}` the record's name, and any other name an answer in the form. An input that is also asked for starts with this value |

The setting is part of the action. A form added or changed on an open branch is listed by
`/lodge` under that branch's name, below the forms on Main, so people can try it before it is
merged. The form says it saves on the branch. Its records come from that branch, and what it
saves stays there. To see every form as it is on one branch, type `/lodge` and the branch's
name, such as `/lodge spring cleanup`. A message the
action sends to Slack, or a change it makes in another connected app, is real. Automations
run only on Main.

Lodge refuses to save a form that leaves out a required input.

Alerts reach Slack three ways, all through this writer with the connection's
grants and a receipt per message:

- **Automations.** An object action with **Write to a connected app**, a Slack
  connection, and **Slack message** fills each field from the action's inputs:
  for example `user` = `{{owner}}`, `copy` = `{{backup}}`, and `text` =
  `{{athlete}} has not replied in 3 days`. An automation binds those inputs to the
  object's properties, so each firing messages that object's owner with the
  backup copied. When the person is a linked record, bind the input to them:
  `{"linked": {"relationship": "responsible_for", "property": "email"}}` reads the email
  of whoever was linked last, and `{"record": "id"}` gives a button the object to act on.
  An object with nobody linked sends nothing. Automations check for changes every two
  minutes.
- **Pipeline notifications.** A notification step with destination **Slack**,
  the project's Slack connection, and **Send to** set to a channel ID, Slack user
  ID, or email posts the step's message (and any upstream rows and deliverable
  link). **Copy** lists people to @mention.
- **Subscriptions.** A project subscription with Slack delivery is sent as a
  direct message from the project's Slack connection to the subscriber, found by
  their Lodge email. The project needs exactly one active Slack connection.
  Until it has one, those notifications wait.

Slack has no idempotency key for posting. The receipt prevents a second post once
Slack confirmed one. A request that timed out after Slack accepted it can post
again when it is retried.

## Refresh, evidence, and access

All three support manual and scheduled **full reads with keyed upserts**,
defaulting to hourly scheduling. They reread existing records to pick up edits,
new comments, and replies to older threads. A read is not an atomic snapshot of
a changing provider. An interrupted scan replays from the beginning. Choose a
cadence that allows a complete scan under the provider's limits.

Nested values are complete JSON strings in table cells. `lodge_source_json`
preserves the enriched record before type inference. Table column normalization
removes the leading underscores from connector context names; keys inside the
preserved JSON retain their original spelling. Existing connector batches,
table transactions, lineage, project/tenant isolation, previews, and purge apply.
Preview shows up to five complete records without writing tables. Purge removes
Lodge's connector-owned data, not upstream records.

Missing records are retained, including records subsequently deleted or made
inaccessible upstream. Copies follow the Lodge project's access controls;
source permission changes do not revoke access to already imported copies.
Choose a project whose readers may see all selected content, and purge data
when authorization or retention changes. Jira is read-only. Asana and Slack
write only through the governed write path described above. None of the three
receives provider webhooks.

Requests never follow redirects or send credentials outside the configured API
origin. Private-network destinations, malformed pages, repeated cursors, and
oversized responses fail explicitly. Failure/cancellation preserves committed
batches and does not mark incomplete scans complete. Replace expired/revoked
tokens through connector settings.

Verification uses provider-shaped responses and real Lodge table persistence.
Live account validation requires a customer token and selected projects/channels;
fixture tests do not establish live provider access.

References: [Jira search](https://developer.atlassian.com/cloud/jira/platform/rest/v3/api-group-issue-search/),
[Jira API tokens](https://developer.atlassian.com/cloud/jira/platform/basic-auth-for-rest-apis/),
[Asana project tasks](https://developers.asana.com/reference/gettasksforproject),
[Asana task stories](https://developers.asana.com/reference/getstoriesfortask),
[Asana workspace teams](https://developers.asana.com/reference/getteamsforworkspace),
[Asana team memberships](https://developers.asana.com/reference/getteammembershipsforteam),
[Asana OAuth scopes](https://developers.asana.com/docs/oauth-scopes),
[Asana personal tokens](https://developers.asana.com/docs/personal-access-token),
[Slack history](https://docs.slack.dev/reference/methods/conversations.history/),
[Slack replies](https://docs.slack.dev/reference/methods/conversations.replies/),
[Asana create a task](https://developers.asana.com/reference/createtask),
[Asana update a task](https://developers.asana.com/reference/updatetask),
[Asana create a story](https://developers.asana.com/reference/createstoryfortask),
[Slack post a message](https://docs.slack.dev/reference/methods/chat.postMessage/),
[Slack edit a message](https://docs.slack.dev/reference/methods/chat.update/),
[Slack open a conversation](https://docs.slack.dev/reference/methods/conversations.open/),
[Slack find a user by email](https://docs.slack.dev/reference/methods/users.lookupByEmail/).
