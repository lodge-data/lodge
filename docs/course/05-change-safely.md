---
title: "Lesson 5: Change safely with branches"
description: Make changes on a branch, choose what to keep with stage and commit, and merge into Main after Lodge checks it, in Lodge and from your AI.
---

import Screenshot from '@site/src/components/Screenshot';
import VideoEmbed from '@site/src/components/VideoEmbed';

# Lesson 5: Change safely with branches

<VideoEmbed src="UoAdkTomd00" title="Lesson 5: Change safely with branches" caption="Watch the lesson, or read it step by step below." />

Theo wants to reroute shipments through El Paso and assign the recovery work
to himself. He does not want half-finished edits on the records the whole team
reads. So he works on a **branch**: a private copy of the project where every
change waits until he merges it.

**Main** is what everyone sees. A branch starts as a copy of Main. Changes on
the branch stay there until they are committed and merged.

## In Lodge

### Switch to a branch

The menu at the top right shows which version of the project you are in. Open
it to switch to Main or to a branch. **Review branches** opens the Branches
page.

<Screenshot id="branch-switcher" caption="The Project version menu lists Main and Theo's branch." />

While you are on a branch, everything you open and edit in the project is the
branch's copy. Switch back to Main and those edits are not there.

### See what changed

Open **Branches** and select a branch to inspect it. **Changes** lists every
record the branch changed, with its status:

- **untracked** or **modified**: the change exists only on the branch.
- **staged**: you picked it for the next commit.
- **committed**: it is saved in a commit and can be merged.

<Screenshot id="branch-changes" caption="EXC-1042's change is committed. EXC-1064's change is not yet." />

Editing a record also touches its links, so one edit can list several changes.
They travel together.

To choose what goes to Main, **Stage** the changes you want, or **Add all**,
then write a message and select **Commit**. A commit never changes afterwards.
Leave experiments unstaged and they stay on the branch.

### Check and merge

Select **Check & merge**. Lodge checks that the latest commit can safely become
Main, for example that no link points at a record that no longer exists, then
merges it. Only committed changes are merged. EXC-1064's open change stays on
the branch.

<Screenshot id="merge-confirm" caption="Lodge confirms before it checks and merges. The branch stays afterward, read only, for review." />

[Version control](../capabilities/version-control.md) explains conflicts,
rebase and excluding changes.

## From your AI

Branches matter most when an AI makes the change. Ask it to work on a branch
and nothing it does reaches Main until you look.

> Make a branch called "Reroute El Paso shipments" in Supply operations. On
> it, set the owner of EXC-1042 to Theo Park.

Your AI calls `create_branch`, then `update_entity_profile` with the branch's
id, so the edit lands on the branch and not on Main.

> Show me everything that changed on that branch.

It calls `list_branch_changes` and lists each change with its status.

> Commit the EXC-1042 change with the message "Assign the El Paso recovery to
> Theo Park".

It calls `stage_branch_changes` for that change and `commit_branch` with your
message.

> Merge it into Main.

It calls `merge_branch`, which runs the same Check & merge. This works only if
you allowed merging when you connected the AI, and only where your own role
lets you merge. Many teams leave that permission off and merge by hand after
reading the changes.

## What you learned

- **Main** is what everyone sees. A **branch** holds changes until you merge
  them.
- **Stage** and **commit** choose what goes to Main. Uncommitted work stays on
  the branch.
- **Check & merge** checks the commit before it becomes Main.
- An AI working on a branch cannot surprise anyone.

Next: [Lesson 6: Find the source of every value](./06-find-the-source.md).
