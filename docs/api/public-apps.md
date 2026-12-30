# Public apps

There are two ways to put a project's data in front of people outside your
Lodge workspace:

- **Your own app, built with the Lodge SDK.** You build and host the frontend.
  Your users sign in with the accounts your app already has (Supabase, Auth0,
  Clerk, Firebase Auth, Amazon Cognito, any OpenID Connect provider, or your
  own backend), and the SDK reads the project as them.
- **A hosted link.** An App Workspace app published at
  `https://<your-lodge-host>/a/<link>`, or at a clean self-serve subdomain
  `https://<slug>.<base>/` (such as `https://basketball.lodge.ac/`) when
  `LODGE_PUBLIC_APP_SUBDOMAIN_BASE` is configured. Open to the people of your
  own organization signed in to Lodge (the default), to your app's signed-in
  users, to guests you invite, or to anyone with the link.

Publishers with manage authority can claim or clear a self-serve subdomain via
`PUT /api/app-workspaces/{workspace_id}/publication/subdomain` without
republishing. Slugs are unique across live publications and tenant custom
domains, included automatically in `verified_hostnames` so the host TLS
reconciler provisions and withdraws certificates, and rendered in place at `/`
on the subdomain without redirecting to `/a/<link>`.

A hosted app is published for your organization unless you choose otherwise.
Publishing records that choice as the app's access policy, so the audit log
shows it like any other access change. Opening it to anyone with the link is
always an explicit choice, in the publish dialog or with
`update_app_publication_access`. An app that does not belong to an
organization must have its access chosen before it can be published.

Publishing an anyone-with-the-link app requires the app itself to be visible to
anonymous visitors. A private or restricted source is refused before creating a
link or changing its access policy. Open **Library**, review the app's sharing,
or explicitly move it from **My files** to a shared folder, then publish again.
This uses the ordinary audited sharing or move flow; Publish never moves the app,
changes its source, or grants access automatically. Signed-in publications retain
their viewers' existing source-access requirements.

Both read through the same public surface, confined to the app's
tenant and project on Main, plus any source projects its owners approved
(see [Source projects](#source-projects)). Anonymous visitors hold no grants and see only
records and fields permitted for public release. Signed-in visitors read as
their verified user or guest identity, with their own grants and the current
access rules. Sign-in controls entry to the app. Authorization controls what
each person can read.

Hosted apps can embed the same ontology network and map panes as App Workspace.
Their reads include entity scores, graph windows and binary layers, geographic
layers, basemap tiles, the project's map overlay images and live map
invalidations. The manifest lists each public
route alongside the signed-in route it serves; the host maps requests through
that catalogue and confines every read to the publication's project and its
approved source projects. Unsupported
features fail with an explicit error. Raw table mappings, saved member views,
unreleased source documents and provenance are excluded. Project file reads
(`GET /api/public-apps/{token}/files/{file_id}/content`) obey the viewer's live
authority and `embed` disclosure: signed-in Lodge members whose project role
grants `asset.read.content` read permitted project files, while anonymous
visitors, guests, and members without `asset.read.content` can read only files
they uploaded directly or files cited as media evidence on readable records.
Playback URLs for audio and video
(`POST /api/public-apps/{token}/files/{file_id}/media-url`) follow the same
rule, and every byte range redeemed from one repeats it, so a viewer who loses
access stops at the next range. An administrator viewing the app as someone
gets a 403 instead of a playback URL, because a view-as session has no viewer
session to redeem it under.
Hosted apps can submit governed
operations—and for authenticated Lodge organization members, read project videos
and storyboards, run resumable or direct file uploads and promotions, make
project-egress-allowlisted outbound fetches, and start or monitor app-approved
pipelines—through the separate authenticated operation transport. Anonymous
visitors, invited guests, and external identity-provider tokens cannot call
these member routes.

The operational projection, `GET /api/public-apps/{token}/ontology/operational-runtime`,
returns the viewer's permitted operational records, properties, states and
relationships. It uses the same handler as the signed-in projection and pins
the request to the app's project, or to one of its approved source projects
named in `project_id`; any other `project_id` is refused as a missing project.
Protected values remain withheld from states, context and execution errors.
Counts include only admitted records and runs. Operational reads do not grant
permission to act; the person's existing capabilities and record policies decide that.

Published operation reads omit historical `source_refs` and freeform
`progress_detail`, with `source_refs_withheld` and `progress_detail_withheld`
indicators. These fields can quote restricted sources without an immutable
disclosure index. Status, stage and completed-stage counts remain available;
the complete citations and progress stay stored for authorized native review.
When `result_withheld` is true, the empty action result means its inputs are
unavailable to this viewer; do not present it as a result with no data.

Entity and property policies still apply to public reads. A shared packed graph
cannot be redacted for one visitor: if public-release restrictions affect its
entities, relationships, coordinates or requested colour property, the binary
read returns `409` with code `public_graph_restricted`. Use the redacted entity
reads in that case. The refusal follows the graph as it is now. Restrictions on
the project's files, documents, tables or pipelines do not refuse it, and neither
does a record that was restricted and has since been opened.

Live map streams carry only invalidation topics, end after 25 seconds and
reconnect from the last cursor. Layer data is read separately through the same
public policy checks.

### What an open link gives out

Anyone holding an anyone-with-the-link app's address can call its read address
directly, so Lodge limits what the link answers, not only what the app shows.
When you publish, Lodge works out from the app's source which entity types it
reads. An anonymous visitor is then answered for those types only: a read that
names another type, or none, is refused with `409` and code
`public_type_not_released`, a record of another type is `404`, and links to
records of other types are left out. People who sign in read as themselves and
are not limited this way.

The publication's `read_entity_types` lists the types. It is `null` when the
app reads in a way no list of types describes, such as a map or network of the
whole project, `getEntityFacets`, or `listEntities` without an `entityType`. The
link then gives out every record in the project that public release allows, and
the build's `warnings` say why. To set the list yourself, declare it in
`lodge.app.json` at the root of the app's source and publish again:

```json
{ "reads": ["job_posting", "news_story"] }
```

## Agent publishing guidance

Read `writeback_warnings` on the saved workspace and publication before release.
Show each warning to the publisher. The build also includes these in `warnings`.
A warning means edits of those fields do not reach their source until its step
is done. While the step is a permission, a reconnect or picking a column,
edits are saved in Lodge and written once it is done; any other step refuses
them meanwhile. Publishing does not grant
source permissions. See [source write-back](../source-writeback.md) and test the
affected edit as its intended user. Read
`listEntityTypes({ withEditLocks: true })` to learn which fields are read-only;
each one carries `read_only_reason`, and the app shows it as read-only with
that reason.

Publishing creates a hosted app link. Its access mode decides who can enter. An
app published without an access choice is `organization`:

- `link`: anonymous visitors, limited to records permitted for public release
  and to the entity types the app reads. Read `read_entity_types` on the
  publication: when it is `null`, anyone with the link can list every released
  record in the project, and the build's `warnings` say why. Tell the user, then
  declare the types under `reads` in `lodge.app.json` and publish again. See
  [What an open link gives out](#what-an-open-link-gives-out).
- `signed_in`: users signed in through the app's configured identity provider.
- `guest_link`: invited, verified guests granted this app, with their own grants.
- `organization`: people in the app's organization signed in to Lodge.

An app that does not belong to an organization has no `organization` audience,
so publishing it without an access choice is refused with `409`; set its access
first. Opening an `organization` app to `link` gives it a new link and the old
one stops working: read the new link from the publication and share that one.

A hosted app shows a small "Built with Lodge" badge and, under its sign-in
card, a "Build your own app like this with Lodge" link. Both are on by
default. When the user asks to hide them, send
`PUT /api/app-workspaces/{id}/publication/badge` with `{"shown": false}`. The
same request takes `utm_source` and `utm_campaign` to name the campaign the
badge's signup link carries. It needs no republish, and the publication read
reports them as `badge_shown`, `badge_utm_source` and `badge_utm_campaign`.
Details are in [The Built with Lodge badge](#the-built-with-lodge-badge).

When the deployment configures a hosted app subdomain base (reported as `subdomain_base` on the
publication state, e.g. `lodge.ac`), you can claim a clean `<slug>.<base>` address atomically by
passing `subdomain_slug` when publishing (`POST /api/app-workspaces/{id}/publication` or
`POST /api/app-workspaces/{id}/publication/builds/{job_id}/publish`), or update/clear it without
republishing via `PUT /api/app-workspaces/{id}/publication/subdomain` with `{"slug": "..."}` or
`{"slug": null}`.

To set a custom browser tab favicon alongside or instead of a sign-in logo, include `favicon` (SVG
markup or a base64 `data:` URL of a PNG, JPEG, WebP, or SVG image, up to 64 KB) inside `theme` when
building or publishing (`POST /api/app-workspaces/{id}/publication/builds` or
`POST /api/app-workspaces/{id}/publication`). Omit `favicon` to restore Lodge's default favicon.

A guest opens only the `guest_link` apps they were granted. Inviting a guest
to an app (`send_link_app_id` on `POST /api/admin/guests`, or
`POST /api/admin/guests/{id}/sign-in-link`) grants it. Grant another app
without an email with `POST /api/admin/guests/{id}/apps`
(`{"app_workspace_id": ..., "send_link": false}`), and take one away with
`DELETE /api/admin/guests/{id}/apps/{app_workspace_id}`, which ends the
guest's sessions on it at once. Both need `tenant.user.manage`. The guest read
lists each granted app with `available`, which says whether the guest can sign
in to it now. Do not tell the user a guest can open an app until it is listed
there with `available: true`.

Sign-in controls entry; each viewer's live grants and record policies control
what they can read. An organization publication does not grant project-wide
editing. Native Lodge users also have their project roles and My files.

A new item lands in its creator's My files, private to them. An app that names
such an item by id fails for everyone else with a not-found error where it reads
it. The app workspace read and every app write result list these items for
their owner as `private_dependencies`. Move them to the project Library with
`POST /api/projects/{project_id}/library/move` before sharing or publishing the
app.

To read more than the project an app is published from, declare source
projects. Send `source_project_ids` (the complete list) with the publish request
(`POST /api/app-workspaces/{id}/publication`, or `.../publication/builds/{job_id}/publish`),
or change them alone with `PUT /api/app-workspaces/{id}/publication/sources`.
The publisher must hold `project.read` on every source and the source must be a
project of the app's organization that may be released publicly, or the whole
change is refused with `422`. A declaration is a request: it reads nothing
until someone who holds `project.member.manage` on the source project approves
it. The publication read lists each source with `status` (`pending`,
`approved` or `revoked`) and `reading`, which says whether the app reads it now.
An agent must not tell its user a source is live until `reading` is `true`.
An external app declares them the same way, with `source_project_ids` on
`POST /api/projects/{project_id}/external-apps` or `PATCH .../external-apps/{id}`.
To read a source, `await sources()` for the approved ids and use `ontologyOf(id)` or `networkOf(id)`
(`await lodge.sources()` / `lodge.ontologyOf(id)` in an external app); omitted, a read is of the app's
own project. Links from the app's project into an approved source show to its viewers too. The App
Workspace preview reads the same sources, read only, once the app is published, limited to those
the previewing person reads. Agents cannot approve a request for the user: the source project
decides, never the publisher. Details are in [Source projects](#source-projects).

A published app's viewers read no document content of their own: their viewer
role never opens a page or a quote. To show the page and quote behind a value,
release documents as evidence. Send `evidence_document_ids` (the complete list)
with the publish request (`POST /api/app-workspaces/{id}/publication`, or
`.../publication/builds/{job_id}/publish`), or change them alone with
`PUT /api/app-workspaces/{id}/publication/evidence-documents`; an external app
sends `evidence_document_ids` on create or `PATCH`. Each one must be a document
the publisher can read (`asset.read.content`) in the app's project or a source
it reads now, not marked as kept out of published apps, or the whole change is
refused with `422`. Viewers then read that document's pages and the quotes cited
from it (`getEntityDocumentCitations(entityId)`), never its original file. The
release is decided again on every read: withdrawing it, deleting the document,
marking it out of published apps, or the publisher losing access ends it at
once. The publication read lists each document with `released`, which says
whether viewers read it now. An agent must not tell its user a document is
visible to viewers until `released` is `true`.

Project file bytes (`getFileContent` / `getFileUrl`, served via
`GET /api/public-apps/{token}/files/{file_id}/content`) follow the viewer's
live authority and `embed` disclosure: signed-in Lodge members whose live
project role grants `asset.read.content` read permitted project files, while
anonymous visitors, guests, and members without `asset.read.content` read only
files they uploaded directly or files cited as media evidence on readable
records.

Play audio and video with `VideoPane` or `getMediaUrl`, served via
`POST /api/public-apps/{token}/files/{file_id}/media-url` under the same rule.
The URL streams by byte range, so the file never passes through the app
bridge. Never load a video with `getFileContent` or `getFileUrl`, not even as a
fallback when playback fails: they read the whole file into memory, and the
bridge refuses any single response over 32 MiB, which a typical video exceeds.

A published link has no project Outbox: email queueing, sending and test
sends answer signed-in Lodge people in the app's preview or run page only. On
the link, `getOutbox` and `updateOutbox` reject with code
`outbox_unavailable_in_public_app`. An app that sends email should catch it,
keep drafting and reviewing, and say that sending works inside Lodge. Agents
must not tell a user that a published link sends email.

To personalize an app ("my athletes"), read `getViewer().linkedRecords`: the
records linked to the viewer that they may read, the same links linked-record
access rules use. Follow relationships from those records instead of matching
the viewer's name or email against records. `getViewer().user` is the
signed-in Lodge user (`id`, `displayName`, `email`), and in the App Workspace
preview the person previewing; use it to name who signed off or left a note.
Operation runs and their events carry `executed_by_display_name` and
`actor_display_name`, so an app's history can say who ran each action.

To check what a viewer would see, an access administrator opens the app as
that viewer from **View as** in Access control: a real guest or person, or a
hypothetical viewer given linked records and claims. The app opens read only,
answers as that viewer through the same row security, refuses every action
and is audited. It runs only in a tab signed in as the administrator who
started the session, and leaves out any marked record that administrator is
not cleared for. Agents cannot open a view-as session.

Protected fields reach an app the way they reach the viewer anywhere else. A
record's properties leave out every field the viewer may not read: the key is
absent, never masked, so app code must treat a missing property as unknown and
never render it as empty or zero. Filters, counts and sums over such a field
skip the hidden values. An edit or action that writes a field the viewer may
not change, on a record the viewer can open, returns 403 whose `detail` is
`{"code": "field_not_editable", "message": ..., "properties": [...]}`, naming
the refused fields. Show that refusal to the viewer; it is not a missing record, and a
retry will not succeed. A record the viewer cannot open still answers 404.

Members can open an authenticated native app at
`/projects/{project_id}/apps/{app_id}/run` with `app.read`, without `agent.use`
or a chat conversation. They do not need a publication. The app runs as that
person; this entry route grants no editing, upload, pipeline, or action rights.
A link with `?branch=<branch UUID>` opens that authorized test version and
labels it as a test; `?branch=main` explicitly opens the project version. An
unavailable or unauthorized test version fails closed. The link does not change
the viewer’s saved branch selection or publish the app. Over MCP, use
`get_app_preview_link` to validate access and return the correct link. A test
link also requires project-read access for the MCP connection and branch-read
access for the viewer.

Pass `view_as` to get a link that opens the app as someone else sees it, at
`/projects/{project_id}/apps/{app_id}/view-as?as=<person>&branch=<branch UUID>`.
`as` is a person's name, `user:<id>` or `guest:<id>`. Opening the link starts a
read-only View as session for the signed-in person, so it needs
`access.rules.write`; the MCP connection cannot start one itself, and the link
carries no access. When several people match, the page asks which one. A guest
only uses published apps, so a guest link opens the published version.

A published app can submit governed operations as a signed-in Lodge user,
with that person's current capabilities, approval policy and audit identity.
Anonymous access, verified guest identity and a publisher-configured identity
provider token do not confer writer authority. The operation transport is not
a general API proxy: it does not expose arbitrary uploads or model-review
endpoints. Inspect the app's actual upload and review calls before recommending
a hosted link for that workflow. Opening the app inside Lodge uses the native
signed-in transport and its normal authorization checks.

After an operation changes a source-backed field, inspect every entry in
`run.result.source_writeback`. An edit its source refuses fails the run, and
nothing is applied: show the reason beside the edited field. On a conflict,
show both values before trying again. Branch edits reach external systems
only when the branch merges.

A run can also succeed without changing a field: read `notAppliedOf(run)`
(`run.result.not_applied`) and show each `message`. A signed-in person's change
replaces an earlier hand edit, while an automation's change leaves it, in Lodge
and in the source alike.

To show whether a computed value is out of date, read
`getEntityComputedValues(entityId)`. Each value written by an operation run or
a pipeline writeback reports `stale` and `changedInputs` (the input record and
the properties that changed since the run), so the app can say "stale since
Layout revision changed". A signed-in app re-runs an operation value with
`applyOperationById(rerun.operationTypeId, { targetEntityId, parameters })`,
which clears it. `rerun.parameters` is present only for a caller who may read
operation runs (`operation.run.read`). Anonymous and guest visitors see the
stale state without the run's parameters and cannot re-run it.

In a native app, `getLiveSourceRow` can read the current row of a registered
Google Sheets source when the viewer has complete table access and the source
connection's read grant. The operation does not grant additional source access.
`previewTable` can read successive pages with `offset`; pin later pages to the
first page's `transaction_id` with `asOfTransaction` so they use one snapshot.
If the response has no transaction ID, a transaction-pinned read is unavailable.
For a native app reading saved workbooks with `query_spreadsheet_workspace`,
use `list_sheets` and bounded `read_range` calls. A range or byte-limit refusal
returns 422; request smaller ranges and preserve the returned revision across
pages. Check the result for an error before displaying workbook data. See
[App workspaces](../app-workspaces.md) for the limits and paging procedure.

Native apps can call `uploadFile` for resumable uploads, progress and cancellation,
including an authorized `folderId`. They use the same upload sessions as the
Library and external TypeScript SDK. The deployment reports its effective file
limit; 50 GB requires the configured whole-file cloud scanner. Uploading never
starts a pipeline. `promoteFile` registers an uploaded video; `startPipelineRun`
can then invoke a declared webhook trigger explicitly configured with
`allow_app_runs: true`. A native caller needs `pipeline.run`, independent of
pipeline editing and tenant administration. `getPipelineRun` reports their own
run's progress: each step's status and start time, and for a running step that
runs a model, the model run's live `progress` (`phase`, the runner's `stage`,
`percent`, `message`, `updated_at`). `cancelPipelineRun` requests cancellation. After a reload,
`listPipelineRuns({ active: true })` finds the caller's own unfinished runs, with
the inputs they submitted, and `listFileUploads()` finds their unfinished uploads
so the same file can resume through `uploadFile(file, { resumeSessionId })`. Both lists cover the caller's items from every app and from Lodge itself in this
project, so an app should show only the uploads and runs it recognizes, for example by
file type or by the shape of the run's inputs. Published app
transports do not expose this surface. See [Large file uploads](file-uploads.md).

To process a saved upload later, use `listVideos({ ownedInFolder: folderId,
limit: 500, after })` on Main. It lists only videos and source files created by
the caller and placed in that folder. Continue after the last video ID until
the page is shorter than the limit. A person can save a video without starting
a pipeline or providing the processing inputs yet.

To include all videos the viewer can access in a folder, including connector
imports, use `listVideos({ inFolder: folderId, limit: 500, after })` with the
same pagination. The folder and each video and source file remain subject to
the viewer's access permissions.

An `update_app_workspace` syntax error returns HTTP 422 with the changed script
path, line, and column. Correct the change and retry against the same revision.
The syntax check leaves module resolution and runtime behavior to the preview.

`create_app_workspace` and `update_app_workspace` return `source_findings`, the
advisory review of the whole saved source tree that Lodge's own app agent
receives, with `source_findings_guidance` saying how to act on them. Each finding
has a `kind`, `path` and `message`. Findings do not block the write. Fix
project-structure findings, `import_unresolved` and `dependency_undeclared`:
each names a build failure, the second a package the source imports that is
missing from package.json dependencies. Over MCP, each successful
`create_app_workspace` and `update_app_workspace` result also carries the app
building and styling rules as a second text block. The write tool descriptions
also give the styling basics before the first write. Theme findings such as
`fixed_palette_color`, `custom_gradient` and `custom_font_family` flag departures
from Lodge's default styling. Use Lodge theme variables unless the person
approved a different palette or typography. Address the findings and inspect
the saved revision in light and dark mode before reporting it ready.

Use `get_app_publication` to inspect publication state and `can_manage`.
Use `get_app_publication_access` to inspect its access policy when authorized.
To publish saved source through MCP, read its revision, call
`start_app_publication_build`, poll `get_app_publication_build` until complete,
and call `publish_app_publication_build`. The build may be stopped with
`cancel_app_publication_build`. The publish result includes the hosted URL, and
the server rechecks permissions and revision before publishing. Builds use the
saved Main workspace; a branch test version must be merged before publication.
A changed
revision needs a new build. The default theme is `{"mode": "system"}`: each
viewer sees Lodge's colors and can switch between light and dark on the hosted
page. A `system` theme's `default_appearance` decides what a viewer who has not
switched sees first, on the app and its sign-in page: `system` (the default)
follows their device, `light` or `dark` opens in that mode. A viewer's own
switch is remembered in their browser and always wins. To pin one mode with the
publisher's colors (such as tenant branding), pass `theme` with mode `light` or
`dark` and its `tokens`; a pinned theme has no switch, and its
`default_appearance` must be `system`. A `system` theme carries no tokens.
Any theme may carry a `logo`, shown above the app's name on its sign-in page:
inline SVG markup or a `data:image/png`, `jpeg`, `webp` or `svg+xml` base64
URL, at most 64 KB. Lodge removes scripts, event handlers, styles and outside
references from an SVG before storing it, refuses an SVG whose reused shapes
would draw too many shapes, re-encodes a PNG, JPEG or WebP without its metadata,
and refuses outside image URLs. The sign-in answer carries the logo beside the
theme. The app's manifest does not carry it. The theme is complete on each
publish, so omit `logo` to publish without one.
`get_app_publication` reports `theme_mode`, `default_appearance` and `logo`. A refusal to inspect settings is not evidence that an
access mode is unsupported. Publishing and access management need the person's
existing capabilities in addition to the connection's API scopes. Publish only
when the person requests it, and keep existing source-access restrictions.

To route an organization publication from a verified custom domain, an
administrator can grant an unrestricted connection `manage:app-domains`.
Use `list_tenant_domains`, `list_landing_apps`, and `list_domain_landings` to
inspect the available destinations, then `set_domain_landing` or
`delete_domain_landing` as requested. These actions require the person's
tenant-settings permission and are audited. Domain registration, DNS
verification, and email-link settings remain tenant administration tasks.

An app template installs a project's app and the verbs it uses into another
project (see `docs/architecture/app-templates.md`). Choose a source app and call `review_app_template` with its `app_id`. Review the returned definitions, include additional runtime dependencies as needed, then send the same selection and its digest as `reviewed_snapshot` to `publish_app_template`. Each source app has its own listing. `list_app_templates` with the target
`project_id` returns each installable template's entity and relationship type
sockets with a suggested binding. Show the person every socket and its
suggestion, and install only with the answers they confirm:
`install_app_template` needs `bind`, `add` or `skip` for every socket, runs on
Main, and refuses the whole install when any part is refused. Read the
response's `needs_fit` and `fit_prompt`: definitions that did not fit were not
created, rules start disabled, pipelines start paused and connectors start
without credentials, so never tell the person the app is fully working until
that is resolved. An install made for a person lands in their My files, private
to them: say so, and move it into a shared folder (`move_items`) only when they
ask for their team to see it. Publishing (`publish_app_template`) snapshots the reviewed
selection, the app and the definitions it uses, and installers get that snapshot until
that app is published again. Pass the same `app_id` to unpublish one app's listing.
Publish or unpublish only when the person asks, and `everyone`
visibility only for a system administrator who asks for it.

When a template is published again with changed definitions, its installs can
update. `list_app_template_installs` shows each install's `version`,
`latest_version` and `update_available`. Update only when the person asks.
`preview_app_template_update` writes nothing and returns every change: new
sockets (ask the person for bind, add or skip, then preview again with their
answers), type changes the update applies or only lists for review,
definitions it installs, updates or leaves for review, every file and package,
and each conflict. Show the person every conflict and never pick a side for
them: a file both sides changed comes with conflict markers, and its answer
is the text they agree on with the markers removed, or deleting it. A package
or action both sides changed needs `yours` or `template`. Then call
`apply_app_template_update` with the preview's `to_version` and `digest`, the
same socket answers, and an answer for every conflict. A 409 means something
changed since the preview: preview again and review it with the person. Read
the result's `fit_prompt`: what needs fit or review was not changed, so do not
tell the person the update is complete until that is resolved.

## Build your own app with the SDK and your existing auth

### 1. Register the app

Over MCP, grant the connection `manage:external-apps`, then use
`list_external_apps`, `register_external_app`, `update_external_app`,
`update_external_app_access`, `test_external_app_access`, and
`revoke_external_app_route`. These tools retain the same project, tenant,
release, Main, audit and anonymous-acknowledgment checks as the Lodge interface.
Prefer asymmetric identity-provider keys over placing shared secrets in an MCP
conversation.

In the project, open **Apps & API access** and select **Register app**. You
need `app.write` and `ontology.data.read` on the project and the tenant
capability `tenant.integration.manage`, and the project must allow public
release (a FERPA-protected project, or one with a restricted export-control
classification, cannot register apps).

The guided setup asks for:

- **Name and origins.** The exact web origins your app runs on, such as
  `https://fans.example.com`. Browsers may call Lodge as this app from these
  origins only. Use https; `http://localhost:<port>` and
  `http://127.0.0.1:<port>` are accepted when you add them, for development.
  Leave the list empty for an app that calls Lodge only from its own server.
- **Who can use it.** Signed-in users of your app (the default), or anyone
  with the app id. Anonymous access must be confirmed explicitly: the app id
  ships in your app's code, so anyone can then read what the app reads.
- **How users sign in.** Pick your identity provider and enter the one value
  it needs (see [Provider setup](#provider-setup)). Lodge fills in the issuer,
  where the signing keys are published, and the default audience; every value
  stays visible and editable. **Test configuration** fetches the keys and
  lists their key ids, or says why it could not.
- **What the app sees.** The token claims `getViewer()` may return.
- **Source projects (optional).** Other projects of the same organization the
  app reads. Over REST send `source_project_ids` when registering
  (`POST /api/projects/{project_id}/external-apps`) or change the complete list
  with `PATCH .../external-apps/{id}`; each project needs `project.read` for the
  person registering, and the app reads nothing from it until that project's
  managers approve (see [Source projects](#source-projects)). The registration
  lists each source with its `status` and `reading`. In the SDK,
  `await lodge.sources()` resolves to the approved project ids and
  `lodge.ontologyOf(projectId)` reads one.

Registering issues the app's **app id**, `lapp_` followed by 32 hex
characters. It is not a secret: it names the app, and the sign-in settings
decide who may use it. Registration, every change and every revocation is in
the audit log. **Revoke** stops the app at once: every request with its id
answers `404`.

### 2. Read as the signed-in user (Supabase and React)

```bash
npm install @lodge-labs/sdk @supabase/supabase-js
```

```tsx
import { createClient as createSupabase } from "@supabase/supabase-js";
import { createLodgeClient } from "@lodge-labs/sdk";
import { useEffect, useState } from "react";

const supabase = createSupabase(
  "https://<project-ref>.supabase.co",
  "<your Supabase publishable key>",
);

const lodge = createLodgeClient({
  baseUrl: "https://<your-lodge-host>",
  appId: "lapp_<your app id>",
  // Called before each read, and again with forceRefresh after Lodge refuses
  // an expired token. supabase-js refreshes the session itself.
  getToken: async ({ forceRefresh }) => {
    if (forceRefresh) await supabase.auth.refreshSession();
    const { data } = await supabase.auth.getSession();
    return data.session?.access_token ?? null;
  },
});

export function Roster() {
  const [names, setNames] = useState<string[] | null>(null);
  const [signedIn, setSignedIn] = useState(false);

  useEffect(() => {
    const { data } = supabase.auth.onAuthStateChange((_event, session) => {
      setSignedIn(Boolean(session));
    });
    return () => data.subscription.unsubscribe();
  }, []);

  useEffect(() => {
    if (!signedIn) return;
    lodge.ontology
      .listEntities({ entityType: "athlete", limit: 50 })
      .then((page) => setNames(page.items.map((row) => row.canonical_name ?? "")));
  }, [signedIn]);

  if (!signedIn) {
    return (
      <button onClick={() => supabase.auth.signInWithOAuth({ provider: "google" })}>
        Sign in
      </button>
    );
  }
  return <ul>{names?.map((name) => <li key={name}>{name}</li>)}</ul>;
}
```

`createLodgeClient` sends the user's token as `Authorization: Bearer <token>`
to `/api/public-apps/<app id>/...`, never a cookie and never a Lodge API key.
When Lodge answers `401` it asks `getToken({ forceRefresh: true })` once and
retries once; a second `401` reaches your code as an `ApiError` with status
401, which means the user must sign in again. Reads revalidate with ETags and
wait out a `429` or `503` that names `Retry-After`, a bounded number of times.

`lodge.ontology` has the bounded reads a public app may make: entity pages
(`listEntities`, `countEntities`), entity batches
(`getEntities`, `resolveEntities`), cohort summaries and snapshots
(`queryEntitiesTimeSeriesSummary`, `getEntitiesTimeSeriesSnapshot`),
relationships and relationship batches (`listRelationships`,
`listEntityRelationships`, `getEntitiesRelationships`), traversal
(`traverseRelationships`), identifier resolution, facets, property values,
entity detail, time series and operational records (`listOperationalObjects`
in TypeScript, `list_operational_objects` in Python). Hosted apps also use the
existing operation SDK, including `applyOperation`, through the authenticated
transport described below. App-provider tokens remain read identities; they
do not grant a Lodge user's authority.

`await lodge.getViewer()` returns who Lodge verified:
`{ signedIn: true, subject, claims, linkedRecords }`, where `subject` is the
token's `sub`, `claims` holds only the claims you allowed, and `linkedRecords`
lists every record linked to the user that they may read (`{ entityId,
entityType, name }`), or `{ signedIn: false, linkedRecords: [] }`.

### 3. Or read from your own server

A backend that holds a Lodge API key reads with `createClient` (TypeScript) or
`LodgeClient` (Python) and forwards results to its users. The key's requests
run in the key's own admission lane (see [Rate limits](rate-limits.md)), not
in the workspace's. Never ship an `exk_` key to a browser.

A backend acting for one user with that user's token uses the app client
instead:

```python
from lodge_sdk import LodgeAppClient

with LodgeAppClient(
    base_url="https://<your-lodge-host>",
    app_id="lapp_<your app id>",
    token_provider=lambda force_refresh: user_access_token,
) as lodge:
    page = lodge.ontology().list_entities(entity_type="athlete", limit=50)
    viewer = lodge.get_viewer()
```

### Generated clients

The generated clients (`sdks/generated/typescript`, `sdks/generated/python`)
expose the same routes as `PublicAppsApi` / `lodge_api_client.api.public_apps`.
Pass the app id as `token` (the path parameter) and the user's token as the
bearer credential (`PublicAppEndUserBearer` in the OpenAPI document):

```ts
import { Configuration, PublicAppsApi } from "./generated";

const api = new PublicAppsApi(
  new Configuration({
    basePath: "https://<your-lodge-host>",
    accessToken: async () => (await supabase.auth.getSession()).data.session?.access_token ?? "",
  }),
);
const page = await api.publicAppPageEntities({ token: "lapp_<your app id>", limit: 50 });
```

```python
from lodge_api_client import AuthenticatedClient
from lodge_api_client.api.public_apps import public_app_page_entities

client = AuthenticatedClient(base_url="https://<your-lodge-host>", token=user_access_token)
page = public_app_page_entities.sync(token="lapp_<your app id>", client=client, limit=50)
```

### Cross-origin requests

A browser app's calls are cross-origin. Lodge answers them for the app's
allowed origins only:

- a preflight (`OPTIONS`) from an allowed origin gets that origin back in
  `Access-Control-Allow-Origin`, with `GET`, `POST` and the headers the SDK
  sends (`Authorization`, `Content-Type`, `If-None-Match`); any other origin
  gets `403`;
- responses name the request's origin only when it is allowed, vary on
  `Origin`, expose `ETag`, `Retry-After` and `WWW-Authenticate`, and never allow
  credentials: cookies are not part of a public read.

Calls from a server carry no `Origin` and need no CORS.

## Provider setup

Every provider below signs its users' tokens with keys Lodge fetches from a
JWKS URL, and Lodge checks every token with them. Lodge needs three values:
the **issuer** (the exact `iss`), an **audience** (`aud`), and the **signing
keys**. The presets derive them; the values below are what they derive.

### Supabase

1. **Project URL.** In the Supabase dashboard, open your project, then
   **Project Settings** (or **Connect**) where the API details are listed, and
   copy the **Project URL**, `https://<project-ref>.supabase.co` (or your
   custom domain).
2. In Lodge, pick **Supabase** and paste the project URL, then select
   **Fill in from Supabase**. Lodge derives:
   - issuer `https://<project-ref>.supabase.co/auth/v1`;
   - keys `https://<project-ref>.supabase.co/auth/v1/.well-known/jwks.json`;
   - audience `authenticated` (Supabase's audience for signed-in users);
   - algorithms ES256 and RS256; the user is the token's `sub` (the Supabase
     user id); claims `sub`, `email`, `user_metadata`, `app_metadata`.
3. **Signing keys.** Use Supabase's asymmetric JWT signing keys (**Project
   Settings → JWT Keys**). With them only Supabase can create tokens, and
   Lodge needs nothing secret. A project that still signs with the legacy JWT
   secret can choose **Shared secret (HS256, legacy)** and paste that secret:
   Lodge stores it encrypted, never shows it again, and replaces it only when
   you enter a new one. Anyone holding a shared secret can create a valid
   token for any user, so move to signing keys when you can.
4. **Test configuration** lists the key ids Lodge found.

In your app, pass the session's access token: `getToken` above for your own
frontend; for a hosted link, see [Hosted links](#hosted-links).

### Auth0

Enter your Auth0 **domain** (`your-tenant.us.auth0.com`, or your custom
domain). Lodge derives issuer `https://<domain>/` (with the trailing slash) and
keys `https://<domain>/.well-known/jwks.json`. Enter your **API identifier** as
the audience, and request access tokens for that audience in your app.

### Clerk

Enter your **Frontend API URL** (from the Clerk dashboard's API keys page, for
example `https://clerk.your-site.com`). Lodge derives the issuer (that URL) and
keys `<Frontend API URL>/.well-known/jwks.json`. Clerk session tokens carry no
`aud`, so create a JWT template that sets `"aud"` to a value of your choice,
enter the same value as the audience, and pass `getToken({ template: "<name>" })`
tokens to Lodge.

### Firebase Auth

Enter your **project id**. Lodge derives issuer
`https://securetoken.google.com/<project id>`, audience `<project id>`, and
Google's published keys for Firebase ID tokens,
`https://www.googleapis.com/service_accounts/v1/jwk/securetoken@system.gserviceaccount.com`.
Pass the user's ID token (`user.getIdToken()`).

### Amazon Cognito

Enter the **region** and **user pool id**. Lodge derives issuer
`https://cognito-idp.<region>.amazonaws.com/<user pool id>` and keys
`<issuer>/.well-known/jwks.json`. Enter your **app client id** as the audience
and pass the user's **ID token**, which carries it as `aud`.

### Any OpenID Connect provider

Enter the **issuer**. Lodge reads `<issuer>/.well-known/openid-configuration`
(through the same guarded fetch as keys), requires the document's `issuer` to
equal yours exactly, and takes its `jwks_uri`. Enter the audience your
provider puts in its tokens.

### Your own backend

Choose **Your own backend** and enter the issuer and audience your backend
writes into its tokens, and either the URL where it publishes its public keys
(JWKS) or the JWKS itself (public keys only; a key with private parts is
refused). Sign with RS256, RS384, RS512, PS256, ES256 or ES384. Every token
needs `iss`, `aud`, `exp` and a non-empty `sub`.

## Hosted links

An App Workspace app can be published at `https://<your-lodge-host>/a/<link>`.
Open the app in its App Workspace and select the globe icon in the workbench
toolbar. Publishing needs the same capabilities as registering an app.

- **Publish** asks who can open the app, then builds the app's saved revision
  with the workspace compiler and stores the output as an immutable bundle
  named by its SHA-256. The access settings are saved before the bundle is
  published, so an app meant for signed-in users is never open to anyone.
- **Republish** builds the current saved revision and serves it under the same
  link. Saves are never public until you republish.
- **Change access** switches between your organization, your app's signed-in
  users, invited guests and anyone with the link, or edits the sign-in
  settings. It takes effect on the next request.
- **Revoke** stops serving the app at once: every public route of the link
  answers 404. Publishing again issues a new link. The access settings stay
  with the app, so a republished sign-in app is still a sign-in app.

Publishing, republishing, revoking and access changes are recorded in the audit
log with the person who did it. Public apps serve the project's Main data, so
publish from Main.

### The Built with Lodge badge

A hosted app shows a small "Built with Lodge" badge in its corner, with a
"Build your own app like this with Lodge" tooltip, and the same line in muted
text under its sign-in card. Both open `https://lodgelabs.ai/signup.html` in
a new tab, without a referrer, carrying:

| Parameter | Value |
| --- | --- |
| `utm_source` | `built_with_lodge` |
| `utm_medium` | `app_badge` |
| `utm_campaign` | the App Workspace id |
| `ref` | the app's referral code, `lr_` and 16 hex characters |

**Naming the campaign.** An app's managers may replace `utm_source` and
`utm_campaign` so signups from one app or program are counted apart, for
example `utm_source=free-tool` and `utm_campaign=match-two-lists` on a free
tool. Each is a lowercase slug of at most 64 letters, digits, `-` and `_`.
`utm_medium` and `ref` never change.

```
PUT /api/app-workspaces/{workspace_id}/publication/badge
{"shown": true, "utm_source": "free-tool", "utm_campaign": "match-two-lists"}
```

A tag left out of the request keeps its value, so showing or hiding the badge
never clears a campaign. A tag sent as `null` returns to its default. The
publication read reports them as `badge_utm_source` and `badge_utm_campaign`,
and the audit entry names the tags the request changed.

The link never names the app, its organization or the viewer. The referral
code is issued when the app is first published and stays the same across
republishes, revokes and new links. The signup page keeps the first `ref`
and utm values it sees for 30 days and sends them with the signup. Lodge
resolves the code to the referring organization and app. A signup with an
unknown or malformed code still goes through and is counted as unresolved.

**Hiding it.** The public link dialog's **Show Built with Lodge** checkbox
(on by default) hides both the badge and the line. It takes effect without
republishing: the manifest reflects it on the next request, and a cached
sign-in page within a minute.

```
PUT /api/app-workspaces/{workspace_id}/publication/badge
{"shown": false}
```

It needs the same capabilities as publishing, answers with the publication
state (`badge_shown`), and is recorded in the audit log as
`public_app.badge.update`.

**Measuring it.** The page reports `viewed` once per browser tab session for
each surface (`chrome` or `sign_in`) and `clicked` on each click to
`POST /api/public-apps/{link}/badge-events` with `{"action", "surface"}`.
That route always answers 204, takes at most 120 events an hour from one
address, and sends `app_badge_viewed` and `app_badge_clicked` to PostHog as
organization events with no person attached, so an app's visitors are never
profiled. An attributed signup sends `referral_signup_requested`. System
admins see signups and organizations created per referring app under
**Signup requests**, from `GET /api/admin/self-serve-signups/referrals`.

### Signing in to a hosted link

For a hosted app whose users sign in, set a **sign-in page** (https) and, if
your site frames the app, its **embedding sites** (exact https origins).

**Redirect.** A visitor without a token is sent to your sign-in page with two
query parameters: `return_to` (the app's page) and `state` (a random value).
Sign the user in, then send them to:

```
<return_to>#lodge_token=<the user's JWT>&state=<state, unchanged>
```

The token travels in the fragment, so it never reaches a server log or a
`Referer`. The page removes the fragment from the address bar before anything
else, accepts the token only with the `state` it issued (once), and keeps the
token in memory. It does not store the token: sessionStorage is readable by any
script on the page's origin, and a reload simply sends the user through your
sign-in page again, which returns at once while their session with you is
alive. If the token stops working (it expired), the page sends the user back
through your sign-in page, at most once a minute; a token that is refused as
soon as it returns shows "Sign-in did not work for this app" with a button,
never another automatic redirect.

A Supabase sign-in page:

```ts
const params = new URLSearchParams(location.search);
const returnTo = params.get("return_to");
const state = params.get("state");
// Only ever return to your Lodge host.
if (!returnTo?.startsWith("https://<your-lodge-host>/a/")) throw new Error("bad return_to");

const { data } = await supabase.auth.getSession();
if (!data.session) {
  await supabase.auth.signInWithOAuth({
    provider: "google",
    options: { redirectTo: location.href },
  });
} else {
  location.replace(
    `${returnTo}#lodge_token=${encodeURIComponent(data.session.access_token)}` +
      `&state=${encodeURIComponent(state ?? "")}`,
  );
}
```

**Embed.** When your page frames the app from one of its embedding sites, the
app asks your page for a token instead of redirecting. It posts
`{ type: "lodge-public-app-token-request", requestId, reason }` to your page
(addressed to your exact origin), and accepts one answer per request: from your
page's window itself, from an embedding site, naming the same `requestId`. It
asks again whenever the token stops working (`reason: "refresh"`). Answer
`token: null` when the user is signed out.

```ts
const frame = document.querySelector<HTMLIFrameElement>("#lodge-app")!;
window.addEventListener("message", async (event) => {
  if (event.source !== frame.contentWindow) return;
  if (event.origin !== "https://<your-lodge-host>") return;
  if (event.data?.type !== "lodge-public-app-token-request") return;
  const { data } =
    event.data.reason === "refresh"
      ? await supabase.auth.refreshSession()
      : await supabase.auth.getSession();
  frame.contentWindow!.postMessage(
    {
      type: "lodge-public-app-token",
      requestId: event.data.requestId,
      token: data.session?.access_token ?? null,
    },
    "https://<your-lodge-host>",
  );
});
// Reload the frame on sign-out so it stops holding the old session.
supabase.auth.onAuthStateChange((event) => {
  if (event === "SIGNED_OUT") frame.src = frame.src;
});
```

The hosted page sends `frame-ancestors` naming Lodge's own sites and the app's
embedding sites only, so no other site can frame it.

**In the app.** App code never sees the token: the page attaches it to the
app's reads. `getViewer()` from `@lodge/sdk` returns
`{ signedIn: true, subject, claims, linkedRecords }` for a signed-in user (only
the claims you allowed) and `{ signedIn: false }` for an anyone-with-the-link
app and in the App Workspace preview, which runs for a Lodge user rather than
one of your app's users. The preview is marked `preview: true` and names the
Lodge user previewing it in `user` (`{ id, displayName, email }`, the shape a
published app gets for a signed-in Lodge user), so a sign-off or note the app
writes can name them; `user` is `null` while an administrator views the project
as someone. Whoever runs an operation, its run records that person as
`executed_by`; an effect records their name with
`{"run": "executed_by_name"}` (see
[Recording who approved and ran an operation](../capabilities/automation.md#recording-who-approved-and-ran-an-operation)).

`linkedRecords` lists the records that represent the person the app runs for,
as far as that person may read them: a coach's staff record, say, so the app
can show "my athletes" by following that record's `manages` relationships. A
signed-in user gets their own links. The App Workspace preview fills it for
the Lodge user previewing the app, and, while an administrator views the
project as someone, for that person or hypothetical persona, never for the
administrator. An anyone-with-the-link visitor gets an empty list. A link to a
record the person cannot read is left out. The preview reads it from
`GET /api/projects/{project_id}/access/me/linked-records`, which answers
`{ "linked_records": [{ "entity_id", "entity_type", "name" }] }`.

### Organization access

**People in your organization, signed in to Lodge** opens a hosted app to the
members of the app's own organization, reading as themselves with their own
keys, clearances and markings. Nothing about sign-in is configured: members
use their Lodge account, or the organization's own single sign-on on its
[custom domain](../admin-panel/custom-domains.md), which can open the app
directly from its root or a path.

The hosted page never sends the Lodge session to the app's public routes.
Instead it exchanges it, with `POST /api/public-app-sessions`
(`{"link": "<link>"}`), for a credential that is:

- random, stored only as its SHA-256;
- valid for this one app, this one member and the one host it was issued on;
- live for ten minutes, renewed by exchanging again while the Lodge session
  lives, and ended at once when the member signs out of Lodge or is
  deactivated.

The exchange answers `404` for an unknown link, an app with another kind of
access, a caller outside the app's organization (or on another
organization's domain), and a member the app's own access rules hide it from.
The page keeps the credential in memory only. Without a Lodge session it sends
the member to this host's sign-in page, which returns to the app, once. An
external app cannot use this access: its users sign in with its own identity
provider.

Moving an organization app to anyone-with-the-link issues it a new link: the
old one may have been listed by its custom domain to every visitor.

### Guest access

**Invited guests** (`guest_link`) are people outside the organization, invited
by email under Admin, Guests. They are not Lodge members and see only the apps
they were granted: inviting a guest to an app grants it, and the guest's page
under Admin, Guests adds or removes others. A guest not granted an app is
answered like an address that was never invited: no link is emailed, and
Google, password and session sign-in all refuse it.
The app's page shows one sign-in card for guests and members alike: the logo,
the app's name, **Sign in with Google**, then one email field and
**Continue**. Continue answers the same for every address (an invited guest, a
member, a suspended guest or nobody), so the card never tells who is invited
or who has a Lodge account. It always goes on to a password. An invited guest
with no password yet is emailed a sign-in link instead, after the answer, so
its timing says nothing either. A guest's first sign-in is one of two ways:

- **Sign in with Google**, offered when the organization stored a Google client
  (`oauth.google.client_id` and `oauth.google.client_secret` in its secrets) or
  the deployment has one. Lodge asks Google for `openid email` only, with
  `state`, a `nonce` and PKCE, and accepts the address only when Google
  verified it and it is exactly the address of an invited, unsuspended guest of
  the app's organization. Register
  `<origin>/api/public-apps/guest/google/callback` as an authorized redirect
  URI of that client, where `<origin>` is `LODGE_FRONTEND_URL` or the
  organization's verified custom domain the app is opened on. The browser
  carries a signed cookie on that callback path for up to ten minutes. Lodge
  clears it when returning the browser to the app.
- **The emailed link** Continue sends: single use, valid for 15 minutes
  (`LODGE_GUEST_SIGN_IN_LINK_TTL_MINUTES`), to the address on file.

Either way the page exchanges a single-use link for a session credential valid
for this app only. Signing in this way verifies the guest's pending record
links that name that address, recorded as `identity_provider` (Google) or
`mailbox` (email). A sign-in that activates the guest or changes their address
or claims answers once their grants are refreshed, up to 15 seconds, so the
app's first page already shows their records. The session lasts 30 days without use
(`LODGE_GUEST_SESSION_IDLE_DAYS`); each use extends it, at most once an hour,
up to 90 days after sign-in (`LODGE_GUEST_SESSION_MAX_DAYS`). The browser keeps
it across tabs and restarts until then. Suspending, removing or signing out a
guest ends every one of their sessions at once.

**Password sign-in.** After a first sign-in by Google or link, the page offers
the guest a password of their own (once; "Not now" holds the offer for 30
days, and the key button in the page's corner opens it any time). Setting one
has three steps: a password of 12 characters up to 72 bytes, an authenticator
app paired from a QR code or key with ten single-use recovery codes, all shown
once, and a 6-digit code from that app. Nothing is live until the code is
accepted. From then on the guest signs in with email, then password, then a
code (or a recovery code). The password step asks for the code only when the
password is right.

- The password belongs to the guest, so to the app's organization. It is
  unrelated to any Lodge account and opens every `guest_link` app of that
  organization the guest was granted. Only a bcrypt hash of it and of each recovery code is stored.
  The authenticator key is encrypted. A code is accepted once.
- Every failure (an address that is not a guest here, a suspended guest, no
  password, a locked password, a wrong password or code) answers the same 401
  in the same time. Attempts are counted per address (30) and per email (10)
  each 15 minutes, answering 429 past either, and 5 wrong answers in a row lock
  password sign-in for 15 minutes (`LODGE_GUEST_PASSWORD_*`). A link still
  works while it is locked.
- **Forgot password?** emails the usual sign-in link. A session that began by
  link or Google in the last 15 minutes may set a new password, with a new
  authenticator and recovery codes, without the old one. Otherwise changing it
  takes the current password and keeps the authenticator. Setting, changing or
  resetting it ends the guest's other sessions.
- Administrators see whether a guest has a password under Admin, Guests, and
  **Reset sign-in** clears it, with the authenticator, and ends every session.
  Setting, changing, resetting, locking out and each sign-in are audited
  (`guest.password_set`, `guest.password_changed`, `guest.password_reset`,
  `guest.password_locked_out`, `guest.password_sign_in_failed`,
  `guest.signed_in` with `method: password`, `guest.sign_in_reset`). No
  password, code or key is logged, audited or put in an address.

| Route | Who | Does |
| --- | --- | --- |
| `POST /api/public-apps/{link}/guest/continue` | anyone | `{email}`, always `202`; emails a link to an invited guest with no password |
| `POST /api/public-apps/{link}/guest/password-session` | anyone | `{email, password, code}` to a session, as `.../guest/session` answers. With no code, a right password answers `401` `code_required` |
| `GET /api/public-apps/{link}/guest/credentials` | the signed-in guest | `{password_set, can_reset}` |
| `POST /api/public-apps/{link}/guest/credentials` | the signed-in guest | `{password, current_password?}` stages a change and answers the new authenticator and recovery codes once |
| `POST /api/public-apps/{link}/guest/credentials/confirm` | the signed-in guest | `{code}` makes it live and answers `{kind, sessions_ended}` |
| `POST /api/admin/guests/{id}/reset-sign-in` | `tenant.user.manage` | clears the password and authenticator and ends every session |

**Members of the app's organization** use the same link and open the app as
themselves, not as guests. A member already signed in to Lodge on the host
opens it directly. Otherwise they use the same card: their email, then their
Lodge password, then their authenticator code when their account has one. The
card tries the password as a guest's first, then through Lodge's own sign-in
with its lockout and policies, and every refusal reads the same. When the
deployment signs members in through an identity provider, the card also shows
that provider's button, which returns them to the app. Accounts of other
organizations cannot open the app this way.

The sign-in page, for guests and members alike, stays on the app's page and
wears the theme the app was published with, opening in its default appearance
until the viewer switches. The 401 answer for a `guest_link`
or `organization` app carries `mode`, `app_name`, `theme`, `badge` (the
referral code and app id, or `null` when the badge is hidden) and, for guest
apps, `google_sign_in`; the app's own CSS stays with the app frame.

### The Apps page

Everyone who opens apps has one page listing them: `/apps` on any Lodge host
or the organization's custom domain. Nothing on it is configured or curated;
it lists exactly the apps whose own access admits the person now, and each
opens full screen with a bar back to the page.

- **Members** of an organization (`GET /api/apps`, signed in) see its hosted
  apps in `organization` or `guest_link` mode that admit them as themselves,
  opened at their link, and every app of the projects where they may read
  apps, opened in the project's runner. An `link` or `signed_in` app opens
  only from a project the member reads. `platform` says whether the person
  also works in Lodge itself (they change something in a project or administer
  the organization). Signing in lands everyone else on this page.
- **Guests** see the `guest_link` apps they were granted that are live and
  readable to them. A guest signed in to any of their apps reaches the page
  from the app's bar. The page signs a guest in for the organization at
  `/apps?org=<organization slug>`, which the emailed link names: email, then
  password and code, or a link by email, or Google. Each sign-in lands on the
  guest's oldest granted app; the page opens each other app with a session
  of that app's own that keeps the original sign-in time and never outlives it.

The page searches apps by name, description, project and organization (`/`
moves to the search, Enter opens the first match), filters them by
organization, project and published status, and groups them by organization or
project. The search and filters are kept in the address; the grouping, order
and layout are kept by the browser. Members can star an app of a project they
read. The star is the one the project's library shows, and starred apps come
first. Each app of such a project also carries when it last changed.

Each app shows a full thumbnail. Members of the app's project see its latest
captured screenshot (`thumbnail_url`). Captures are rendered as an
administrator and can show records others may not read, so everyone else,
guests included, sees the app's cover instead: its logo, or its initial, on a
color of its own.

| Route | Who | Does |
| --- | --- | --- |
| `GET /api/apps` | a signed-in person | `{organization, display_name, email, platform, apps: [{id, name, description, logo, project_id, project_name, opens, href, thumbnail_url}]}`; `?include_apps=false` answers `platform` with no apps |
| `GET /api/public-apps/{link}/guest/apps` | the signed-in guest | `{organization, display_name, email, apps: [{name, description, link, logo}]}` |
| `POST /api/public-apps/{link}/guest/open` | the signed-in guest | `{link}` of a listed app to a session for it, as `.../guest/session` answers; `404` for any other |
| `GET /api/public-apps/guest-apps/{org}` | anyone | `{name, google_sign_in}`; `404` for an unknown organization or on another organization's domain |
| `POST /api/public-apps/guest-apps/{org}/continue` | anyone | `{email}`, always `202`; emails an Apps page link to an invited guest with an app and no password |
| `POST /api/public-apps/guest-apps/{org}/sign-in-link` | anyone | `{email}`, always `202`; emails an Apps page link whether or not the guest has a password |
| `POST /api/public-apps/guest-apps/{org}/password-session` | anyone | `{email, password, code}` to `{session, expires_at, renewable_until, link}`, the session for the app named by `link` |
| `GET /api/public-apps/guest-apps/{org}/google` | anyone | starts Google sign-in; the callback returns to the Apps page |

## Source projects

A published app, hosted or external (`lapp_`), reads the project it was
published or registered from. Its publisher or registrant may also declare
other projects of the same organization as *source projects* so one app can
show records from several projects. An external app declares them when it is
registered or updated (see [Register the app](#1-register-the-app)); the
requests of both kinds of app share one list in the source project, with the
app kind shown. A source is readable only while all
of these hold, and the database enforces them for every record read, not only
the application:

1. **Declared by a publisher who can read it.** Adding a source needs
   `project.read` on it. If the publisher later loses read, or is deactivated,
   the source stops reading on the next request until someone who still reads
   it declares it again.
2. **Approved by the source project.** The request appears under **Project
   members**, in *Published apps that read this project*, and at
   `GET /api/projects/{project_id}/publication-source-requests` for people with
   `project.member.manage`, who also approve
   (`POST .../{request_id}/approve`) or revoke and refuse
   (`POST .../{request_id}/revoke`). A revoked request stays revoked until the
   publisher declares the source again, which makes it a new pending request.
3. **A live app.** An unpublished (revoked) publication, one whose app
   workspace is archived, or a revoked external app registration reads nothing
   from any source. Publishing again after revoking creates a new publication
   whose sources are pending again.
4. **Same organization.** A source in another tenant is refused when declared
   and ignored by the database if the rows ever disagree.

Each viewer still reads as themselves: an anonymous visitor reads only open records of a source,
and a guest reads what their own grants allow. A link from the app's project to a record of a
source shows while that source is read and the record is released to the viewer; a link into any
other project stays hidden. A source later flagged as not releasable publicly stops serving at once.
Naming a project the app does not read in `project_id` returns the same `404` as a missing project.

An administrator's **View as** session for an app reads the same sources its
viewers read.

### Reading a source from app code

`GET /api/public-apps/{app}/viewer` reports `source_project_ids`, the sources
the app reads right now. In a hosted app, `sources()` returns them and
`ontologyOf(sourceId)` / `networkOf(sourceId)` give `client.ontology(projectId)`
/ `client.network(projectId)` reads of that project; in an external app,
`lodge.sources()` and `lodge.ontologyOf(sourceId)` do the same. Path-routed
reads (`/projects/{source}/ontology/effective`, the basemap), query reads, and
read-only POSTs with `project_id` in the body (also the cacheable `q` form) all
forward the id as `project_id`. The server alone decides, and answers `404` for
a project the app does not read. The nil id
(`00000000-0000-0000-0000-000000000000`) that embedded panes send, and no
`project_id` at all, mean the app's own project. The App Workspace preview
reads the approved sources the signed-in author can also read
(`viewer_source_project_ids` of `GET /api/app-workspaces/{id}/publication`),
never writes them, and refuses any other project.

## What visitors can read

Anonymous readers have no grants. Verified readers use their own user or guest
identity and live grants; sign-in alone does not grant a restricted record.

- **One project, its approved sources, and Main.** Every request is confined to
  the publication's tenant, Main, its project, and the source projects their
  owners approved. A request that names any other project, in the query, the
  path or a body, is refused with the same `404` body as a project that does
  not exist; a foreign or draft run id cannot open another project or branch.
- **Normal record policies.** Read and public-release (`embed`) requirements
  apply to records, properties, derived state, context, errors and counts.
- **Governed reads.** The same ontology and network handlers serve permitted
  entity pages, relationships, time series, operational records and maps.
  Raw tables, project source files and private member workspaces stay outside
  this transport. The one exception is the source row behind a tagged value,
  read as described next.

### Where a value came from

Values an app tags with `lodgeRef`, `lodgeDerivedRef` or `valueRef`
(`@lodge/sdk`) open a source menu on the hosted page. The page reads it at
`GET /api/public-apps/{app}/value-source?entity_id=...&property_name=...` (or
`relationship_id=...`) with the viewer's own app credential, so a guest and a
member each see their own answer. The response lists the value's sources (the
table, its row number and readable cells, the connection or file it came from,
or a released document passage), the upstream chain, and `withheld: true` when
anything was left out. Each piece passes the checks the app's other reads use,
as the viewer:

- The record and property: row-level security and the read and `embed`
  requirements. A refused record or property is the uniform `404`.
- Each source table, document, connection and lineage step: it must be in the
  app's project or an approved source project, and pass row-level security and
  `embed`. A document must also be released as evidence.
- Each source row: read through the governed table reader, less any column
  whose `embed` requirement the viewer does not meet.

Anything withheld is left out whole, with no id, name or locator. A step
reached only through a withheld step is left out too. The menu then says
"Some sources aren't shared with you." The answer is never cached
(`Cache-Control: private, no-store`).

A derived value (`derivedSum`, `derivedCount`, `derivedValue` and the other
`derived*` helpers) opens as a breakdown. The page reads it at
`POST /api/public-apps/{app}/value-breakdown` with each record the value read
once, the properties it read from it, and how the app says it computed the
value:

```json
{
  "refs": [{"entity_id": "...", "property_names": ["amount", "due_date"]}],
  "how": {"op": "sum", "measure": "amount", "where": "status is open"},
  "path": [{"dimension": "state", "key": "open"}],
  "search": "acme",
  "sort": "impact",
  "order": "desc",
  "offset": 0,
  "limit": 25
}
```

`refs` names 1 to 100,000 records, each an `entity_id` or a `relationship_id`;
`path` is the drill path (at most 4 steps); `sort` is `impact` (largest
measure first), `name` or `field:<column>`. The answer counts the
contributors (`shown`, `hidden`, `deleted`), names the measure, its total and
the table column (`field`) that holds it, and returns the ways the current level groups (record type, status, linked
record, category, month or year, each group with its count and amount), the
record table's columns, and one page of records (each with the `property` its
own source menu opens on: the measure when the value read it, otherwise the
first property it read). Each record resolves in a
project the app reads, as the viewer, through the same governed reads as
`/value-source`: a record the viewer may not read counts as `hidden` and adds
nothing else, and a property value whose `embed` requirement the viewer does
not meet is counted as `withheld` and left out of every total and grouping.
The answer is never cached (`Cache-Control: private, no-store`). Opening a
record reads its detail from `/value-source`. The signed-in Lodge menu reads
the same answer at `POST /api/ontology/value-breakdown?project_id=...`.

### Acting as the signed-in person

A hosted public app can propose, approve, execute, cancel or revise an operation
only after normal Lodge sign-in. The host exchanges that session at
`POST /api/public-app-sessions` for a short-lived `lov_` credential bound to
this publication, host and person. Cookies, raw Lodge tokens, API keys,
publisher-configured identity tokens and guest-to-record links do not become
writer credentials. A publisher cannot confer another user's authority by
choosing an issuer or signing key.

The manifest's `operation_routes` describes the existing operation endpoints.
It is transport metadata, not an app-specific role or permission list. Each
request runs the unchanged handler as the actual person with their current
project capabilities, record read/write rules, release restrictions, approval
policy, version checks and audit actor. Role and session revocation take effect
on subsequent requests. The publication supplies its actual app id for audit;
frame-supplied project, branch and app headers cannot change that binding.
Public proposals are always attributed to the signed-in person. App code cannot
claim an automated producer or supply trusted source evidence; those fields are
rejected before creating a run. Validation refusals also use `no-store`.

The host keeps read and operation credentials separate. Operation calls keep
their original method and body, use `no-store`, and are never automatically
replayed after a failure. If a proposal requires review, the host opens the
existing Lodge review card using the person's normal Lodge session. App code
cannot approve an agent's held output by presenting itself as a human reviewer.
Operation events preserve their complete stored payload. Published apps receive
governed audit metadata with `payload_withheld: true`; raw historical payloads
can contain inputs no longer indexed on the current run and are not released
through the app. The native review card uses the ordinary signed-in audit path.

Responses carry the same identifiers a signed-in reader sees. An identifier
grants nothing without a credential.

## Capacity

Public requests never take the in-flight request slots of the owner
workspace's people. Each app has its own concurrency lane (by default 400
requests in flight across the deployment), each visitor at most 16 and each
address at most 64. A signed-in visitor is the user, by a hash of the token's
subject, so one user cannot take more than a visitor's share; an anonymous
visitor is the browser's random visitor id, or the address. A request over a
limit is refused with `429` and `Retry-After: 1` before any work runs. Inside an
app, summary reads wait it out on their own and other reads reject with the
status and retry hint for the app to handle; the TypeScript and Python SDKs
retry a read that names `Retry-After`, a bounded number of times (an app
client makes only reads).
Public requests still count toward the workspace's API call and transfer
allowances. Operators tune the lanes with `LODGE_PUBLIC_APP_MAX_CONCURRENT_REQUESTS`,
`LODGE_PUBLIC_APP_MAX_CONCURRENT_PER_VISITOR` and
`LODGE_PUBLIC_APP_MAX_CONCURRENT_PER_ADDRESS`.

Every public read also runs under a database budget: each statement at most
15 seconds and all of a read's statements together at most 30 seconds
(`LODGE_PUBLIC_APP_STATEMENT_TIMEOUT_MS`, `LODGE_PUBLIC_APP_REQUEST_BUDGET_SECONDS`).
A read the app code or a handler asks to run longer is still held to it. A read
cut off by the budget answers `503` with `Retry-After: 5` and the code
`public_read_budget_exceeded`; narrow the read and retry. Signed-in reads are
not affected.

API keys have a lane of their own too: a key's requests no longer draw from
the workspace's request ceiling. The ceiling per key comes from the workspace
plan (**Concurrent requests per API key** in the tenant's resource settings,
otherwise the workspace's concurrent-request ceiling) and can be set per key
with `max_concurrent_requests` when the key is issued.

## Caching

Read results and cache identity include the verified principal and access
context. Only anonymous requests to an anyone-with-the-link app may use shared
caches. Personalized reads, including optional sign-in on an open link, use
`private, no-cache` and vary on `Authorization`; every reuse revalidates the
credential and current access. Operation transport responses are always
`no-store` and never enter the read cache.

| Route | Anyone with the link | Signed-in users | Validator |
| --- | --- | --- | --- |
| `GET /api/public-apps/{link}` (manifest, hosted only) | `public, no-cache` | `private, no-cache` | `ETag`, 304 |
| `GET /api/public-apps/{link}/bundle/{sha256}` (hosted only) | `public, max-age=31536000, immutable` | `private, max-age=31536000, immutable` | `ETag` is the hash, 304 |
| `/api/public-apps/{id}/ontology/...` and `/network/...` reads | `public, max-age=30, stale-while-revalidate=300` | `private, no-cache` | strong `ETag`, 304 |
| `/api/public-apps/{id}/realtime/operational-map/events` | `no-store, no-transform` | `no-store, no-transform` | none |
| `GET /api/public-apps/{id}/viewer` | `private, no-store` | `private, no-store` | none |

On the server, the operational runtime, entity page and relationship reads are
also cached per viewer: a repeat of the same read by the same principal, while
none of its data, access or publication inputs changed, returns stored bytes
after the credential and access checks above. A grant, revoke or data write
makes the next read compute again.

Operators tune the anonymous read lifetimes with
`LODGE_PUBLIC_APP_CACHE_MAX_AGE_SECONDS` and
`LODGE_PUBLIC_APP_CACHE_STALE_WHILE_REVALIDATE_SECONDS`. After a revoke, or
after an anyone-with-the-link app switches to signed-in users, a shared cache
may serve a response it already holds until it revalidates (at most the
max-age plus the stale-while-revalidate window). A bundle is content-addressed
and immutable, so a cache that fetched it may keep it: never put secrets in app
code.

Each catalogued read-only `POST` is also served as a `GET`
whose JSON body travels base64url-encoded (no padding) in `q`, up to 16,384
characters, so a CDN can cache it. Encode the body canonically (sorted keys, no
whitespace) so equal reads share one entry. The public host does this
automatically and falls back to `POST` for larger bodies. Authenticated operation
requests never use this conversion.

## Security model

- **Tokens are verified completely, on every request.** Lodge refuses a token
  over 8 KB before parsing it, and accepts only a signed compact JWT whose
  algorithm is in the app's allowlist, whose signature verifies with a key of
  the matching type, whose `iss` equals the configured issuer exactly, whose
  `aud` names a configured audience, whose `exp` is in the future and whose
  `nbf` and `iat` are not, within the configured clock skew (0 to 120 seconds),
  and whose `sub` is a non-empty string. Tokens with critical header
  extensions are refused.
- **Asymmetric by default.** The allowlist holds RS256, RS384, RS512, PS256,
  ES256 and ES384. `none` is never accepted. HMAC algorithms (HS256, HS384,
  HS512) are accepted only by an app that chose a shared secret, so a public key
  can never be used as an HMAC secret. Shared secrets are at least 32
  characters, encrypted at rest with the same mechanism as connector
  credentials, never returned by the API, and recorded in the audit log only as
  set, replaced or kept.
- **Keys are fetched safely.** Key sets and discovery documents are fetched by
  the server through its egress guard: https only, every address of the host
  and of every redirect public, the connected peer checked, at most 256 KB, 5
  seconds. Key sets are cached per app for as long as the provider's
  `Cache-Control` says, between one minute and one hour. A token naming an
  unknown key id refetches the set (keys were rotated) at most once per 30
  seconds per app, so invented key ids cannot flood the provider or Lodge, and
  a failed refetch keeps the known keys.
- **One answer per failure.** An unknown, malformed, revoked or
  no-longer-releasable link or app id answers the same `404`, checked before
  any token, so a token cannot probe for links. With a usable link, a missing
  token answers `401` with `WWW-Authenticate: Bearer realm="lodge-public-app"`
  and any invalid token the same `401` with `error="invalid_token"` added (RFC
  6750); the body, which names the sign-in page, is identical for every
  failure.
- **Never a Lodge credential.** On public routes Lodge never reads a bearer
  token as a Lodge session or API key. The proxy drops Lodge cookies and
  tenant and branch headers on public app requests. The Google guest callback
  receives only its dedicated sign-in cookie. The end-user token is passed
  through only on `/api/public-apps/`.
- **No token in logs.** A refused token is logged with the failed check only;
  a user is named in logs and admission lanes only by a hash of their subject.
- **Links and ids.** A hosted link is `exapp_` followed by 192 bits derived
  from a random per-publication value and the deployment secret; Lodge stores
  only its SHA-256 and that random value. An external app id is `lapp_` and 128
  random bits, stored as is: it identifies the app and is safe to publish.
- Every request revalidates the link or id, the app and project binding, the
  access settings and the project's public-release policy.
- The hosted page loads no session, project or branch data. It verifies the
  bundle against the manifest's hash (subresource integrity) and runs it in the
  sandboxed app host, which has no network access (`connect-src 'none'`); all
  data flows through the public bridge, which holds the user's token.
- The `/a/` page can be framed only by Lodge-owned `joinlodge.com` origins and
  the app's embedding sites, and sends no referrer.
- Refused links are audited (at a bounded rate per API process, so guessing
  cannot flood the audit log); served visits, verified and refused tokens, and
  the policy and marking decisions made for visitors, are counted in metrics
  rather than written as one audit row per request.
- Entity detail withholds source titles and locators, provenance, proposal
  counts and resolution state; lifecycles (which carry operation runs) are not
  public.

App processing triggers run on Main because their shared ingress ledger is
operational state on Main. Call `listPipelineTriggers` before uploading so an
unsupported branch is rejected before a large transfer. File uploads retain
their normal branch scope; run status remains confined to its branch and caller.
`listFileUploads` and `listPipelineRuns` list only the caller's own sessions and
runs.
