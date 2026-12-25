---
hide_table_of_contents: true
title: Branches and approvals
description: Isolate risky changes on project branches, verify integrity before merging, and review proposed operations in the approvals queue.
---

import VideoEmbed from '@site/src/components/VideoEmbed';

import AnnotatedScreenshot from '@site/src/components/AnnotatedScreenshot';

# Branches and approvals

Projects version like a repository. A branch is a real, isolated copy of the
project's working state — entities, relationships, tables, and workspaces —
where risky changes can be made, reviewed, and either merged back to Main or
discarded. Approvals are the complement for single operations: when an agent
or teammate proposes a governed change that needs a human decision, it waits
in the approvals queue.

For what staging, commits, readiness checks, conflicts, rebase, and merge mean,
and the practices that keep branches fast, see
[Version control](./version-control.md).

## The active version

The version pill in the header shows which project version you are working
in. Everything you open — assets, graphs, tables, chat — reads and writes
that version. Switch between Main and any branch from the pill.

<AnnotatedScreenshot
  src="/img/govern/branch-switcher.png?v=4536d30be5e3"
  width={352}
  alt="The project version dropdown open, showing Main and an active branch."
  caption="The header pill is the ambient project version. Every surface follows it."
  callouts={[
    {label: "Switch versions", x: 3.977, y: 19.815, width: 69.318, height: 77.778},
  ]}
/>

A branch is not a simulation or a dry run: work done on a branch is real and
durable, it just lives on that branch until merged. Deleting a branch hides it
in **Deleted branches** without destroying its data; **Restore** returns it.

<VideoEmbed src="HaqyP9tQE5o" title="How to delete a branch you no longer need" caption="A short how-to video. The steps are written out here too." />

To delete a branch, open **Branches**, select the branch, then select **Delete** and **Delete branch**.

## Branch integrity

The **Branches** tab inspects a branch independently of the version selected
in the header. Selecting a branch in this list does not check it out or stop
an agent. Use **Check out** explicitly when you want to work in that branch.

Search and filter changes, page through the complete list, and select a change
to inspect its full name, summary, and recorded details. Commit history opens
the immutable changes recorded by a selected commit. Unknown whole-branch
counts are not shown as zero; inspection never runs the full merge checks.

**Add all** stages every eligible uncommitted change, not only the visible
page. Staging, unstaging, committing, and merging run in the background with
progress and cancellation. Cancelling staging keeps the batches already
staged; committing is atomic. A failed request exposes a retry control.

**Check & merge** verifies committed resources against the branch worktree,
relationship endpoints, evidence, conflicts with Main, and active work before
promotion. A failed check prevents promotion and remains visible in the run
report. Only committed work is promoted. An API key granted `merge:branches`
can start the same Check & merge; see
[Merging from the API](version-control.md#merging-from-the-api).

Merging retains the source branch, commit history, change ledger, and remaining
uncommitted work. The merged branch is read-only and stays available for review;
it is not automatically deleted. Deletion remains a separate recoverable action.
Restoring a deleted merged branch restores its read-only merged state.

<AnnotatedScreenshot
  src="/img/govern/branch-integrity-checks.png?v=0a86e9cc4e85"
  width={948}
  alt="The Branches tab showing the supplier-review branch, its working changes, and commit and merge controls."
  caption="Review and stage branch changes here. Check & merge runs the integrity checks before merging."
  callouts={[
    {label: "Branch list", x: 0.000, y: 9.353, width: 22.046, height: 9.592},
    {label: "Integrity checks", x: 21.730, y: 74.940, width: 78.270, height: 7.074},
    {label: "Commit and merge", x: 22.574, y: 90.887, width: 76.793, height: 7.674},
  ]}
/>

## Approvals

<VideoEmbed src="XLxSYb1dzRE" title="How to approve an action that is waiting" caption="A short how-to video. The steps are written out here too." />

The **Approvals** tab is the queue of proposed operations waiting for a human
decision. When an agent runs in Approve mode, or a pipeline or teammate
proposes a governed operation, the proposal appears here with the exact
change; you can review, edit, and decide.

App Workspaces expose the same queue from the approvals control over the app
preview. When an app creates a request that needs approval, the queue opens in
place so the operator can review, approve, and execute without navigating away.

<AnnotatedScreenshot
  src="/img/govern/approvals.png?v=ed45c04306ac"
  width={948}
  alt="The Approvals tab with its empty state explaining when proposals appear."
  caption="Proposals from agents and teammates wait here for review. An empty queue means nothing needs a decision."
  callouts={[
    {label: "Approvals queue", x: 26.160, y: 48.974, width: 47.679, height: 35.385},
  ]}
/>

Approved operations execute with full provenance: who proposed, who approved,
and what changed. See [Security and governance](./governance.md) for the
policy model behind these gates.
