# App templates

An app template packages one selected app and its dependencies for installation in another project. Installing never copies the
template's records and never imports its schema by default. The template's
entity and relationship types are its **sockets**: the installer binds each one
to a type the target project already has, adds it on purpose, or leaves it
empty. Everything installed is an ordinary app, operation type, rule, pipeline,
agent task, function and connector in the target project, editable like
anything built there by hand.

App templates extend the project definition copy used by self-serve use cases
(`backend/modules/projects/definition_copy`). A use case copies a whole template
project into a new, empty project. An app template installs the verbs and app of
a template project into an existing project, binding its nouns instead of
copying them. Both read definitions with the same readers and create them with
the same create helpers and id map.

The backend lives in `backend/modules/app_templates` (catalog, sockets, bindings,
fit, naming, plan, install, fit prompt, and the update modules: `update_plan`,
`update`, `app_merge`, `text_merge`, `type_changes`, `definition_changes`,
`update_sockets`, `update_ids`, `installs`) and `backend/api/app_templates`
(routes, update routes).

## What a template carries

Publishing reads the template project from Main, non-archived, and stores the
installable definitions as an immutable version of the template (see
[Catalog and publishing](#catalog-and-publishing)). Installs read the latest
version, and an install can later update to a newer one (see
[Updating an installed app](#updating-an-installed-app)).

| Kind | Installed | Names rebound |
| --- | --- | --- |
| Entity types | Only when the installer chooses **Add** for that socket | n/a |
| Relationship types | Only when the installer chooses **Add** for that socket | Endpoint types |
| App (exactly one) | Always, plus `lodge.template.json` | Read at runtime from the bindings file |
| Operation types | When they fit (below) | Target type, effect entity and relationship types, `linked:` refs |
| Operational rules | When they fit and their operation type is installed. Always disabled | Entity type, states and properties in the trigger, condition and parameter bindings |
| Functions | When every socket their content names is bound to a type of the same name or added | n/a |
| Agent tasks | Same as functions | n/a |
| Pipelines | When every step fits. Triggers paused | `ontology_query` and `property_writeback` type, relationship, state and property names |
| Connectors | Always, configuration only: type, display name and `config_json`. No credentials, status disconnected | n/a |

Tables, transforms, models, mappings, documents, records and Library folders are
not part of an app template. Publishing refuses a template whose installable
definitions name an id outside that set (connectors, pipelines, operation types,
rules, agent tasks, functions, entity and relationship types and the app of the
template itself). An id of an archived definition counts as outside the set, so
archiving something the app or a rule still names refuses the next publish. The
refusal names every offending definition and id at once.

Select an app in Library > Apps, then choose **Publish as app template**.
You can also open Publish and choose the app there. Review the included definitions
and the reason for each. References by ID, every type, link and action the app's
`lodge.template.json` binds, and structural ontology references are followed
recursively. An app that reads its names through `lodge.template.json` publishes
with all of them, and a `lodge.template.json` that is not valid JSON, or not an object, refuses
the review and the publish. Under **Review runtime dependencies**, select any
definitions custom code resolves dynamically or by name. Review the resulting package before
publishing. Each app has its own listing, audience, screenshots and update history.

## Sockets and bindings

The included entity and relationship types are sockets.
For each one the installer chooses exactly one of:

- **Bind** to an existing active type in the target project. An entity socket
  binds only to a type of the same stratum (operational or world). A
  relationship socket binds only to a type whose endpoints accept the bound
  endpoint types. A `*` endpoint accepts any type.
- **Add** the template's type to the target project under its template name.
  Refused when the target already has a type of that name, deprecated types
  included. An added relationship type's endpoints are the bindings of its
  template endpoints.
- **Skip**. Nothing that names the socket is installed. A relationship socket
  whose endpoint socket is skipped must be skipped too.

Every socket must be answered, and an answer for a socket the template does not
have is refused. Binding validation names every problem in one refusal.

Suggestions are computed for each socket, in order: same name, a type alias
equal to the socket name, same display name (case-insensitive), otherwise none.
Only candidates the socket could bind to are suggested: an entity type of the
same stratum, a relationship type whose endpoints accept the suggested endpoint
bindings. A suggestion is a default the installer can change, never an
automatic decision.

## Fit

After every socket name is replaced by its binding, an installable item **fits**
when every entity type, relationship type, state and property it names exists
on the bound target type. Only states and properties the template's own type
declares are checked. A name the template type does not declare (a built-in
such as `canonical_name`) is not a socket name and is passed through. States are
read from the bound type's `operational_config`. Property names are read from
its declared properties. Relationship property names are checked on the bound
relationship type. Items that do not fit are not created. They are listed in
the install report under `needs_fit`, each with the complete template
definition and the names it is missing, in these forms:

- `state follow_up on builder_candidate`
- `property next_action on builder_candidate`
- `property note on any entity type`
- `property weight on relationship type builder_touch_for`
- `entity type person (skipped)`
- `operation type set_follow_up (not installed)`

Functions and agent tasks hold code and prose that cannot be rebound
mechanically. A socket name appearing there as a whole identifier (`deal`, not
`dealer`) is a reference. They fit only when every socket they reference is
added or bound to a type of the same name. Otherwise each renamed socket is
reported as `entity type deal, named directly in content that cannot be
rebound, is bound to builder_candidate`.

Items also depend on each other by id. An item that names a template
definition which does not install does not install either, repeated until
nothing changes, and is reported with `<kind> <name> (not installed)`. The app
and connectors always install. A template id they hold that names a definition
that did not install is replaced by the nil UUID
(`00000000-0000-0000-0000-000000000000`), and the fit prompt lists every such
replacement so the agent can rewire it.

Operation, agent task, function and pipeline names that already exist in the
target project are installed with the lowest free numeric suffix from 2
(`log_touch_2`). Two items of one install never take the same name. A suffixed
name longer than the kind's name limit is refused with a 409, never shortened.
The bindings file records the installed name of every operation, so an app reads
operation names through it.

## The bindings file

Every installed app gets `lodge.template.json` at its source root:

```json
{
  "template": {"id": "<template id>", "name": "Pipeline CRM", "version": 2, "installed_at": "<iso>"},
  "entity_types": {"deal": "builder_candidate", "touch": "builder_touch", "person": null},
  "relationship_types": {"deal_touch": "builder_touch_for"},
  "operations": {"log_touch": "log_touch", "set_follow_up": null}
}
```

`version` is the template version the app is on; an update rewrites the file
for the new version. A `null` value means the socket was skipped or the
operation did not fit. A
template-aware app imports this file and resolves every type, relationship and
operation name through it. An app that hardcodes names is rewired by the fit
pass.

## Fit pass

Installing returns a `fit_prompt`. The app opens in a new agent conversation
seeded with the installed app, and the prompt is sent as the first message. It
states the bindings, the installed items with their installed names, each
`needs_fit` item with its complete template definition and missing names, and
every template id replaced by the nil UUID. The agent adapts what did not fit to
the project's ontology and rewires app code that does not read the bindings
file, through its normal tools and approvals.

## Updating an installed app

An install remembers where it came from, so a newer version of its template
can be pulled into it the way a fork pulls from upstream. The installer's own
edits are kept, every conflict is shown to them, and nothing is overwritten
without their answer.

### Install provenance

`app_template_installs` records, besides the bindings and the report:

| Column | Meaning |
| --- | --- |
| `version_id` | The template version the install is on |
| `base_app` | The app as the template wrote it for this install (files, directories, packages), with the install's names and ids. The base of the next merge |
| `installed_ids` | Template definition id to the id the install created |
| `updates` | Every update applied: versions, time, actor and its report |

`base_app` is the template's side, not the merged result, so an edit the
installer made stays theirs in every later merge. Installs made before
versioning have version 1, an empty `base_app` and `installed_ids` matched by
kind and name from their report. With an empty base, every file both sides
have and that differs is a conflict.

### Update available

`GET /api/projects/{project_id}/app-template-installs` lists the project's
installs whose app the caller can see, with `version`, `latest_version`,
`update_available` and `template_status` (`available`, `unpublished`: archived
or no longer visible to the project, `deleted`: the template project is gone).
An install has an update only while its template is available and has a later
version. `?app_workspace_id=` narrows the list to one app's install. The App
store page lists the installs with an **Update to version N** button, and an
app with an update shows **Update available** in its toolbar, which asks only
for that app's install.

### What an update does

The preview and the apply compute the same plan. The base is the install's
version and `base_app`; the template's side is the new version rebound through
the install's sockets with its ids remapped to the install's; the installer's
side is the project as it is now.

**Sockets.** Sockets are matched across versions by their template id. An
established socket keeps the installer's binding. A socket new in the version
needs bind, add or skip, like at install (the walkthrough asks first). A
socket the new version removed is listed for review and the installer's type
is kept.

**Record and link types.** On a bound type:

| Template change | Update |
| --- | --- |
| A property or state added | Added to the installer's type |
| A property or state removed or changed | Listed for review, not applied |
| Name, description, icon or other display fields | Follows the template only on a type the install added from the template and the installer has not changed since |
| Stratum, parent, link ends or cardinality | Listed for review, not applied |
| The socket renamed or removed, or the installer's type gone | Listed for review |

**Definitions.** Each template definition is matched to the installer's copy
through `installed_ids`:

| Case | Update |
| --- | --- |
| New in the version, or never installed, and it fits | Installed, like at install |
| New or changed, and it does not fit | Listed as needing fit, with what is missing |
| Never installed, does not fit, and unchanged since the base | Nothing: the install already reported it |
| Operation type the template changed, the installer did not | Updated (its name and record type stay the installer's) |
| Operation type the template changed how it runs or who approves it (`approval_policy`, `side_effect_kind`, `execution_adapter`, `adapter_config`), even when the installer did not change it | Needs the installer's answer, field by field, like a conflict: keep yours or take the template's |
| Operation type both changed | Conflict: keep yours or take the template's |
| Operation type moved to another record type | Listed for review; an action's record type cannot change |
| Function, agent task, pipeline, rule or connector the template changed | Listed for review with the template's definition, not applied |
| Anything the template removed, or the installer deleted | Listed for review; nothing is deleted or added back |

**App files.** A line-based three-way merge per file:

| Base, yours, template | Result |
| --- | --- |
| Only the template changed it | The template's file |
| Only you changed it, or both made the same change | Yours |
| Both changed different lines | Merged |
| Both changed the same lines | Conflict, with `<<<<<<< yours`, `=======` and `>>>>>>> template vN` markers |
| Both added it with different text | Conflict |
| You deleted it and the template changed it, or the reverse | Conflict |

A conflicted file is answered with its resolved text (no markers left) or
deleted. Packages merge per package the same way, with a conflict answered by
yours or the template's. Source directories merge as sets. Template ids in the
new version's files are replaced with the install's ids, and ids of
definitions the update creates are replaced with the created ids.

**Apply.** In one transaction on Main: type patches, new definitions through
the normal create services, operation type updates, then the app through the
revision-guarded app write. The preview returns a `digest` of everything it
shows. The apply recomputes the plan, under a lock on the install row, and is
refused with 409 when the digest differs: the app, the installer's types or
the template changed since the review. When something needs fit or review,
the result carries a `fit_prompt` that opens an agent conversation to finish
the update with the installer.

### How this uses Lodge version control

An update writes the app through `update_app_workspace`, like any other app
edit. That write records the app as it was before the update in
`asset_versions` and records an app source edit (`tool_name`
`app_template.update`) in the asset state log. The app's own history
therefore shows the update like any other edit, and the state before it is
kept. Type and definition changes go through their own services and their own
history.

Three parts are new because the existing version control cannot express them:

| New part | Why the existing system does not cover it |
| --- | --- |
| `app_template_versions` | `asset_versions` holds snapshots of project assets of a registered asset kind, with the tenant taken from the asset's row and an optional project branch. A template version is a publication that installers in other organizations read. The catalog reads it through one reviewed cross-tenant path, not through `asset_versions`, which every project asset kind shares |
| `app_template_installs.base_app` | The merge base is the template's side rebound for one install. The app was never in that state, so storing it as an app version would put a state into the app's history that it never had |
| The three-way text merge (`text_merge`, `app_merge`) | Project branch merges carry commits between branches of one project and report a resource changed on both sides as a conflict to resolve whole. An install spans two projects, and the merge has to combine line edits inside one file |

Installs and updates are Main-only (`app_template_installs` and
`app_template_versions` are reviewed Main-only tables), so an update never
runs on a project branch.

## Catalog and publishing

`app_templates` holds one row per published source app:

| Column | Meaning |
| --- | --- |
| `project_id` | The template project |
| `source_app_id` | Source app, unique within the project |
| `tenant_id` | The template project's organization |
| `visibility` | `organization` (installable in that organization) or `everyone` (any organization) |
| `name`, `description` | Catalog card |
| `category` | Store category: `sales`, `operations`, `projects`, `service`, `people`, `finance` or `inventory`, or null |
| `version` | The latest version number, 1 for the first publish |
| `published_by`, `published_at`, `archived_at` | Audit |

`app_template_versions` holds every published version, never changed after it
is written:

| Column | Meaning |
| --- | --- |
| `template_id`, `version` | The template and the version number, unique together |
| `definition` | The installable definitions, captured at publish |
| `contents` | Names of what an install adds besides the app, for the store listing |
| `published_by`, `published_at` | Who published this version, and when |

People with `project.settings.write` publish from the Library: open **Apps**
under Shared files or My files, and the toolbar shows **Publish as app
template**. Selecting a published app opens its listing for editing.

Publishing requires `project.settings.write` on the template project and passes
its export controls. `everyone` requires a system administrator. Publishing runs
on Main only. Publishing again updates the card and, when the installable
definitions changed, adds the next version. An unchanged republish (a new
description or category, say) adds no version. Template edits reach new
installs only when the owner republishes, and reach existing installs only
when their installer updates. Unpublishing
archives the row and leaves earlier installs untouched. Publishing an archived
template again restores the same row.

A project never lists or installs its own template.

### Store listing

The **App store** in the project sidebar, under Library, lists every template
the project can install. People with `app.write` see it. **New > App from
template** in the Library opens the same store inside the install walkthrough,
and installs into the folder being browsed. Each template is a card with its
cover screenshot, name, publisher and description. A search matches each word
against the name, description, publisher, the record and link types it asks you
to connect, and its actions. A category filter lists the categories at least one
template is filed under. The publisher picks the category in the publish dialog,
and republishing without one clears it. Opening a card shows the template's
listing before anything is installed:

- its screenshots, larger, with the rest selectable below
- its publisher, who can install it, when it was published and its full description
- **What you connect**: each record type with its description and statuses, and
  each link type with the record types it joins
- **What it adds to your project**: the app, plus the names of its actions
  (display names), rules, automations, agent tasks, functions and connections
  (configuration only, no credentials)
- how installing works

**Install** on the listing moves to the binding form. Everything on the listing
comes from the catalog entry, so it opens without another request. The names
under **What it adds** are recorded in `contents` when the template is
published, like the snapshot, so they change only when the owner republishes.

Screenshots are images the publisher adds in the publish dialog. They belong to
the selected source app (`app_template_screenshots`), so
a publisher adds them before publishing and the listing shows a change at once,
without republishing. A template holds at most six, in order, and the first is
the card's cover. Each is a JPEG, PNG or WebP of at most 4 MB. The stored type
comes from the image's own bytes, never the request, and images are served with
`nosniff`. Anyone a published template is visible to reads its screenshots
through that template, under the catalog's own visibility rule. Members of the
template project read them there. A template without screenshots shows the app
mark and its name in place of a cover. Each image is decoded, so it must be a
real JPEG, PNG or WebP of at most 8192 by 8192 pixels. A screenshot's id is its
ETag, and the image routes answer a matching `If-None-Match` with 304.

### Start from an app

A new self-serve organization's first login opens `/projects/{project_id}/start`,
**Start from an app**. It shows the featured templates: those published for
everyone, or every installable template when none is. Picking one opens its
listing and the same install walkthrough. Links on the page browse the whole
App store (when it holds more than the featured templates), open the empty
project's Library, and open the setup checklist. The checklist's **Build your
first app** step links back to it.

`app_template_installs` records each install: template, target project, the
installed app, the bindings, the full report and who installed it. Creating the
app also emits an asset-created event whose payload names the template id, the
template project and the install id. Installs never synchronize afterward.

## API

| Method and path | Purpose |
| --- | --- |
| `GET /api/app-templates?project_id=` | Templates installable into the project, with their sockets and suggested bindings, the names of what they add (`contents`) and their screenshots |
| `GET /api/app-templates/{template_id}/screenshots/{screenshot_id}?project_id=` | A listing screenshot of a template installable into the project |
| `GET /api/projects/{project_id}/app-template` | Card for the selected `app_id`, 404 when unpublished |
| `POST /api/projects/{project_id}/app-template/review` | Review the selected `app_id` and optional `additional` dependency IDs. Returns included definitions, reasons, problems and a digest. |
| `POST /api/projects/{project_id}/app-template` | Publish the reviewed app using `app_id`, `additional`, `reviewed_snapshot` and card metadata. Older requests without an app ID retain single-app project snapshot behavior. |
| `DELETE /api/projects/{project_id}/app-template` | Unpublish the selected `app_id` |
| `POST /api/projects/{project_id}/app-templates/{template_id}/install` | Install with bindings; returns the report |
| `GET /api/projects/{project_id}/app-template-installs` | The project's installs, each with its version and whether it has an update. `app_workspace_id` narrows it to one app's install |
| `POST /api/projects/{project_id}/app-template-installs/{install_id}/update/preview` | Everything an update to `to_version` (latest when omitted) changes, every conflict, and a `digest`. Takes answers for new sockets. Writes nothing |
| `POST /api/projects/{project_id}/app-template-installs/{install_id}/update` | Apply the previewed update with `to_version`, `digest`, socket answers and an answer for every conflict: `files` (`{"content": ...}` or `{"delete": true}` by path), `dependencies` and `definitions` (`yours` or `template`, definitions keyed by template id) |
| `GET /api/projects/{project_id}/app-template/screenshots` | The template project's listing screenshots, in order |
| `POST /api/projects/{project_id}/app-template/screenshots` | Add a screenshot (raw JPEG, PNG or WebP body) at the end |
| `PUT /api/projects/{project_id}/app-template/screenshots` | Reorder (`ids` names every screenshot once) |
| `DELETE /api/projects/{project_id}/app-template/screenshots/{screenshot_id}` | Remove a screenshot |
| `GET /api/projects/{project_id}/app-template/screenshots/{screenshot_id}` | One of the project's own screenshots |

Install request:

```json
{
  "entity_types": {"deal": {"bind": "builder_candidate"}, "touch": {"add": true}, "person": {"skip": true}},
  "relationship_types": {"deal_touch": {"add": true}}
}
```

Install runs on Main, in one transaction, through the normal create services:
added entity types (parents first), added relationship types, functions, agent
tasks, connectors, pipelines (triggers paused), operation types, rules
(disabled), then the app. Any service refusal rolls back the whole install and
names the item that was refused.

Installed items are placed in the Library like any other create. A request that
names a folder in `X-Lodge-Library-Folder` places them there, which is what the
Library's **New > App from template** does for the folder being browsed.
Without a folder, a person's install lands in their My files, private to them
until they share or move it (see [My files](../auth/data-access.md#my-files)).

Capabilities, all checked before anything is written:

| Route | Requires |
| --- | --- |
| List, a listing screenshot | `project.read` and metadata export controls on the target project, and the template installable into it |
| Card | `project.read` on the template project (the card holds no template content) |
| Publish, unpublish | `project.settings.write` on the template project. `everyone` also needs a system administrator |
| Add, reorder, remove screenshots | `project.settings.write` on the template project, on Main. Adding also passes its export controls. While the template is published for everyone, adding and reordering need a system administrator; removing does not |
| The project's own screenshots | `project.read` on the template project |
| Install | `app.write` on the target project, an active IRB if the project requires one, export controls, and the create authority of every kind the plan creates |
| List installs | `app.read` and metadata export controls on the project; installs whose app the caller cannot see are left out |
| Preview an update | `app.write` on the project and on the installed app itself, content export controls, Main |
| Apply an update | As preview, plus an active IRB if required, write export controls, the create authority of every kind the update creates, `ontology.schema.write` or `ontology.relationship_type.write` for type changes it applies, and `operation.type.write` when it updates an operation type |

Create authority per kind:

| Kind | Project capability | Tenant capability |
| --- | --- | --- |
| Entity types | `ontology.schema.write` | n/a |
| Relationship types | `ontology.relationship_type.write` | n/a |
| Functions | `pipeline.read` | `tenant.ontology.manage` |
| Agent tasks | `pipeline.read` | `tenant.pipeline.manage` |
| Connectors | `asset.write.content` | n/a |
| Pipelines | `pipeline.read` | `tenant.pipeline.manage` |
| Operation types | `operation.type.write` | n/a |
| Rules | `operation.rule.write` | n/a |
| App | `app.write` | n/a |

Errors: invalid bindings 400, missing authority 403, unknown or unpublished
template 404, a branch selected, a name past its limit or a create service
conflict 409.

Install response:

```json
{
  "install_id": "...",
  "app_workspace_id": "...",
  "created": {"operation_types": 3, "rules": 1, "pipelines": 1, "agent_tasks": 1, "entity_types": 1, "apps": 1},
  "needs_fit": [{"kind": "operation type", "name": "set_follow_up", "missing": ["property next_action on builder_candidate"], "definition": {}}],
  "fit_prompt": "..."
}
```

`created` lists only kinds the install created.

## Changes from the original design

Building against the real code changed these points of the first draft:

- **Versions at publish.** The draft had installs read the template project
  live. Project-read row security hides a project's apps and definitions from
  anyone who is not a member, so an installer in another project, or another
  organization, could not read the template at all. Publishing now stores the
  installable definitions as an immutable row of `app_template_versions`. This
  gives installers a stable published version instead of whatever the owner is
  editing, and gives updates a base to merge from.
- **Exactly one app.** The bindings file, the fit prompt and the report each
  describe one installed app, so publishing refuses zero or several.
- **No `derived_from` lineage edge.** Lineage edges cannot cross projects. The
  install row and the app's asset-created event carry the provenance instead.
- **Card route.** `GET /api/projects/{project_id}/app-template` was added so the
  template project can show its own published state.
- **Declared-only checks.** Checking every property name an item mentions would
  refuse built-in properties the target always has. Only names the template
  type declares are sockets.
- **Opaque reachability.** "Every socket they can reach" is defined as every
  socket named as a whole identifier in the function or agent task content,
  plus id dependencies settled to a fixpoint.
- **Nil references.** The app and connectors always install, so their references
  to definitions that did not install become the nil UUID and are listed for the
  fit pass, instead of pointing at an id in another project.
- **Own project, suffix limit, export controls.** Installing into the template's
  own project is refused, a suffixed name past its column limit is refused, and
  publishing passes the project's export controls like any other read of its
  content.
