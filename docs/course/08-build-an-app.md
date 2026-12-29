---
title: "Lesson 8: Build an app"
description: Use and change a Lodge app that reads your records and runs your actions, and see every run in the record's history, in Lodge and from your AI.
---

import Screenshot from '@site/src/components/Screenshot';
import VideoEmbed from '@site/src/components/VideoEmbed';

# Lesson 8: Build an app

<VideoEmbed src="suul0TFYfMI" title="Lesson 8: Build an app" caption="Watch the lesson, or read it step by step below." />

The Data Map is for building. Most of the team needs something simpler: one
screen that shows the problems and offers the next step. That is an **app**.

A Lodge app is a small web app that lives in the project. It reads the
project's records, with the same access rules as everything else, and its
buttons run the project's actions. Nothing in an app goes around Lodge. Every
change it makes is an action run, recorded on the record it changed.

## In Lodge

### Open the app

Logistics Control came with the starter. Open it from the Library. It opens in
its workbench: the running app, with **Edit** to change its source and
**Rerun** to rebuild it.

<Screenshot id="app-workbench" caption="Logistics Control in its workbench, with the alert queue, the map and the selected exception." />

### Use it

Select EXC-1042 in the alert queue and press **Reroute via El Paso**. The app
runs the project's Reroute via El Paso action, one of the actions that came
with the starter. The exception moves to
Investigating, the map draws the recovery route, and the units exposed drop
to 2,400.

<Screenshot id="app-rerouted" caption="After the reroute, EXC-1042 is Investigating on the El Paso recovery route." />

Press **Restore disrupted route**. That runs the Restore original route
action, and EXC-1042 is back in Needs review on its original route.

<Screenshot id="app-restored" caption="After the restore, Reroute via El Paso is offered again." />

### See what the app did

Every press was an action run, recorded on the record. Open **Data Map**,
then **Explore**, then **Work items**, and select EXC-1042. **Lifecycle** shows
its current state and how long it has been there. **History** lists every
state change, newest first. **Next** shows any automation that is watching it,
such as Maya's rule from Lesson 7, still off.

<Screenshot id="operation-history" caption="EXC-1042's history: rerouted to Investigating, then restored to Needs review." />

### Change it

Select **Edit** to open the app's source files. Change them yourself, or ask
an AI to, then select **Run** to rebuild. Each save is a new **revision** of
the app. Others see a new revision as soon as it is saved, and people outside
the project see only the revision you publish, in Lesson 9.

## From your AI

Your AI builds apps the way Lodge's own app agent does. It reads the rules
first, so its apps use Lodge's map for any map, open records in dialogs, and
show errors instead of hiding them.

> In the Logistics Control app, add a column to the alert queue showing each
> exception's owner.

Your AI calls `get_app_workspace` to read the source and the current
revision, then `update_app_workspace` with only the files that change. If
someone else saved the app in the meantime, Lodge refuses the save and says
so, and the AI reads the new revision before it tries again.

> Give me a link to preview the app.

It calls `get_app_preview_link` and returns a link to the running app.

> I want to see this by region.

It makes your own test version, changes the app there and sends you the link.
Everyone else keeps the current app. You can find it again in My files, under
Your test versions.

> Show me the app on the Returns branch as Maria.

The same tool returns one link that opens that branch of the app as Maria sees
it, read only. It works for people who can use View as.

> Reroute EXC-1042 via El Paso, the same as the app's button.

It calls `create_operation_run` for the Reroute via El Paso action, then
`execute_operation_run`. The run shows in the record's history exactly like a
press of the button, with your name on it.

## What you learned

- An **app** reads the project's records and runs its actions. It never goes
  around Lodge.
- Every press is an action run in the record's **History**.
- Each save is a **revision**. Publishing in Lesson 9 picks one.

Next: [Lesson 9: Publish and share](./09-publish-and-share.md).
