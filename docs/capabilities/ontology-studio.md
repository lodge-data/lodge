---
hide_table_of_contents: true
title: Data Map
description: Define the project's vocabulary, watch the extraction pipeline, and operate curation queues from one project tool.
---

import AnnotatedScreenshot from '@site/src/components/AnnotatedScreenshot';
import VideoEmbed from '@site/src/components/VideoEmbed';

# Data Map

Each project has one Data Map for defining, checking, and working with its data. It is a project tool, so it cannot be created, copied, moved, renamed,
shared, or deleted as a file. The project and active branch identify the Data Map being edited; My files never provides private Data Map editing. Open **Data Map** from the project sidebar.
Personal view settings remain private. Legacy Studio links open the project tool
without publishing or deleting their saved view settings or Data Map data. New visits open **Explore**, with **Items** for the
project's objects and **Work items** for operational objects and lifecycle
boards. **Design** defines the model and its extraction pipeline. **Operate**
contains actions and pipelines that act on those objects.

Activity highlights follow work into its mode and section: resolution highlights
**Design** and **Duplicates**, extraction and projection highlight **Design** and
**Pull from files**, and object lifecycle activity highlights **Explore**. Hover
or focus a highlighted destination to see the work and its status. A spinner
indicates execution; queued, paused, and approval-waiting work stays highlighted
without a spinner. Lifecycle action labels distinguish actions awaiting approval,
outputs awaiting review, actions ready to run, and actions running.

## Design: the overview

The Design overview is the pipeline pulse: documents in extraction scope,
extraction progress, graph size, resolution decisions awaiting review, and
curation queues, followed by anything that needs attention. The vocabulary
card counts kinds and links, and Problems reports whether anything needs fixing.

<AnnotatedScreenshot
  src="/img/getting-started/data-map-overview-current.png?v=f4a1d78b27ae"
  width={948}
  alt="The Data Map Design overview showing pipeline stages, attention queues, kinds and links, and problems."
  caption="The overview shows the whole pipeline at a glance. Open any queue directly, or ask the agent to work through it."
  callouts={[]}
/>

## Design: blueprint

Blueprint defines kinds, link kinds, and details. Real-world kinds describe people, places, and companies; work kinds describe orders, tickets, and jobs. Kinds can belong under broader kinds.

Each side of a link kind can use a kind from another project of the same organization. In **New link kind**, choose the project for the side, then one of its kinds. The project of each side is fixed once the link kind exists. Link lists name the other project, for example "team in Athletics". A person sees a cross-project link only when they can read both projects.

<AnnotatedScreenshot
  src="/img/getting-started/data-map-current.png?v=e93e73789935"
  width={948}
  alt="The Blueprint page listing the project’s real-world kinds."
  caption="Kinds, links, and details each have their own tab. New kind opens the creation walkthrough."
  callouts={[]}
/>

Selecting a kind opens its editor: display name, description, what it belongs under,
icon and color, other names, and details. Renames and retirements go through
guided flows so downstream references move together instead of breaking.

The **Details** tab labels merge suggestions as a preview based on up to
50,000 distinct observed values. **Browse source items** opens the stored
items, whose full values remain available independently of that preview.
Large suggestion scans show **Computing…** and retry after the background
computation finishes. The agent uses the same bounded computation and reports
when suggestions are still pending.

<AnnotatedScreenshot
  src="/img/getting-started/data-map-kind-current.png?v=c9501b271b22"
  width={800}
  alt="The kind editor open for Supplier, showing its name, parent, icon, and other names."
  caption="The kind editor changes identity, hierarchy, and presentation; Save applies it to the Data Map."
  callouts={[]}
/>

The remaining Design sections follow the pipeline: **Pull from files** (document
batches and what was parsed), **Duplicates** (identity decisions and their
review queue), **Review** (facts to review, extracted documents held for
review, possible duplicates, new kinds found in your files, and details that may be the same), **Check for problems**
(the structural report), and **Backups & import** (snapshots, OWL import/export, and
rename migrations).

### See resolution runs and decisions

<VideoEmbed src="4yd9lkNfyDY" title="How to see resolution runs" caption="A short how-to video. The steps are written out here too." />

1. In the Data Map, open **Design**, then **Duplicates**.
2. Choose the record type under **Resolve**.
3. Open **Runs** to see recent runs, newest first, with the contract version each used and its status.
4. Open **Decisions** to see pairs waiting for a person. Select **Review** on a pair to merge it or keep it separate.

### Configure extraction

Choose **Configure extraction contract** for a source in **Design > Pull from files**.
Select the extraction behavior, allowed kinds and link kinds, then
review and save. **Select all** selects every active type in that picker,
including types outside the visible or searched rows. **Clear** restores the
unrestricted scope: an empty type list allows every active type. Live status
refreshes preserve the current step and edits. Closing and reopening the form
loads the saved contract again.

### Pull from a table

Choose **New extraction run > Table rows**, select the table, and review its
active mapping. A single active mapping is selected automatically; choose one
when several are active. **Start extraction** queues the existing mapping and
shows persisted worker progress and cancellation. Tables without an active
mapping offer **Configure mapping**. A failed mapping lookup offers a retry
instead of treating the table as unconfigured.

The mapping panel loads the selected table's mapping status independently of
its columns. Relationship targets load when editing a mapping, so opening a
table's existing mappings does not wait for all project mappings or tables.

### Review extraction before it reaches the graph

By default, document extraction writes entities and relationships straight into
the graph. To check them first, open **Review > From files** and set the mode
to **Hold extraction for review**. From then on each extracted document waits in
the queue instead: nothing it produced is written, and a re-extracted document
keeps its previously accepted contribution until the new one is decided.

Open a document to see its entities grouped by type and its relations, each with
the quote and page the extractor cited. Clear the checkbox on anything wrong
(a relation is left out with either of its entities), add an optional note, and
choose **Accept** or **Reject**; the next pending document opens automatically,
and Ctrl or Cmd+Enter accepts. Select several documents in the queue to accept
or reject them together. Accepting writes exactly the checked items, records who
decided, and queues entity resolution for the types it wrote. Changing the mode
and deciding require the tenant ontology management capability.

## Explore

**Items** is the Library-style item browser. **Work items** contains the
operational objects, their lifecycle boards, and tables.

**Explore → Items** browses the project's accessible items using the
Library's search, kind filters, selection bar, and row controls. Type icons and
colors come from the Blueprint. Select a kind to narrow the list, search
by name, and double-click an item or press Enter to open its info page in the
workspace tab strip. Related info pages open alongside it; the Studio stays
open with its browsing state intact. The selection toolbar's details button
opens a quick inspector beside the list.
The loaded count and **Load more** expose pagination. **See blueprint** opens
the kind in **Design → Blueprint**; the Studio remains available as a workspace tab.
The kind list includes work items and follows the current access scope.
**Refresh items** and Data Map refresh reload both items and kind counts.

### Add an item by hand

You can add an item without uploading a file or connecting a source.

1. In the Data Map, open **Explore**, then **Items**.
2. Choose **New item**, pick its kind and give it a name.
3. Fill in the details you know. A detail that changes over time also asks for the date it started being true.
4. Choose **Save**, or **Save and add another** to keep going with the same kind.

If an item of that kind already has the name, Lodge links to it instead of creating a second one. To connect
items, open one and choose **Link to record**. You need permission to change data in the project. A project
with no kinds yet offers **Create a kind** first.

## Operate

**Actions** contains the governed operations defined for each type.
**Automations** contains rules that run when objects change. Actions defined on a
type remain available on the objects in Explore, network workspaces, and apps.

### Set action approvers

In the action setup walkthrough, open **Choose execution and approval** and
select **Require approval**. Under **Who can approve?**, choose **Selected
roles**, then check each role allowed to review this action. The picker includes
roles available across the tenant and roles defined for this project. Those
members must also have `operation.run.approve`; selecting a role does not grant
that permission.

Clear **Allow the proposer to approve their own request** to require another
reviewer for user-proposed requests, including requests from that user's agent.
Review the approval settings on **Review before saving**, then save. Choosing
**Anyone with approval permission** removes the role restriction while retaining
the self-approval setting.

## Working with the agent

The project agent can drive the same surface with the studio open: it reads
the vocabulary, validation report, and runs, defines and updates types
through the same validators, and works curation queues. The composer
permission mode governs every write — **Plan** refuses writes, **Approve**
shows the exact change for your decision, and **Auto** applies without
prompting.

Continue with [Network workspaces](./network-workspaces.md) to explore the
resulting graph, or [Applications](./applications.md) to build an operational
surface on top of it.
