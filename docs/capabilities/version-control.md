---
title: Version control
description: How branches, staging, commits, readiness checks, conflicts, rebase, and merge work in a Lodge project, and how to use them well.
---

# Version control

A Lodge project versions like a code repository. **Main** is the shared,
published state of the project. A **branch** is a separate working copy of the
project where you can change things without anyone on Main seeing them until
you merge. This page explains each step of that workflow in plain terms and
closes with the practices that keep it fast. The
[Branches and approvals](./branches-and-approvals.md) page shows where each
control lives in the app.

## Branches

A branch starts from Main as it is when you create it. While a branch is
checked out in the header, everything you open, build, run, or ask an agent to
do reads and writes that branch. Records you have not changed are read from
Main; the first time you change one, the branch keeps its own copy. Main never
sees branch data, and two branches never see each other's.

Branch work is real, not a simulation. Tables, files, workspaces, pipelines,
ontology types, entities, relationships, identity resolution, and run history
all live on the branch until you merge them or delete the branch.

Scheduled pipelines, polling connectors, and automatic triggers run only on
Main. A branch keeps their definitions, and you or an agent can start a run
there by hand.

Deleting a branch is recoverable: the branch moves to **Deleted branches** with
its data, commits, and history intact, and **Restore** brings it back.

Saved history keeps its data restrictions. Restoring an older version carries
those restrictions into the restored asset, and merging a branch preserves its
protected history. Making a current asset visible to more people does not give
them access to its older restricted versions.

## Changes, stage, and commit

The **Branches** tab lists every change on the branch, in one of these states:

| State | Meaning |
| --- | --- |
| Untracked or modified | The change exists only on the branch. It will not be merged. |
| Staged | You selected the change for the next commit. |
| Committed | The change is part of a saved commit and can be merged. |

**Staging** is choosing what goes into the next commit. Stage only the finished
work you want on Main; leave experiments and scratch work unstaged. **Add all**
stages every eligible change on the branch, not only the page you are looking
at.

A **commit** saves the staged changes as a fixed, named set with your message.
A commit never changes afterwards: if you edit a committed resource again, the
new edit shows as modified until you stage and commit it too. To drop work from
the next merge without deleting it, use **Exclude changes**; it writes a new
commit without the selected changes and records why.

Staging, committing, and merging run in the background with visible progress
and a cancel control, so a large branch never blocks the page. A commit is
all-or-nothing: if it fails or is cancelled, nothing is half-committed and your
staged selection is still there.

## Readiness checks

**Check & merge** first checks that the latest commit can safely become Main.
A merge proceeds only when every check passes; a failed check stops it and
stays visible in the run report with the records it concerns. The checks
confirm that:

- the branch has a commit, and the commit matches what is on the branch;
- no run on the branch (a materialization, resolution, or pipeline run) is
  still going;
- committed records carry their source evidence;
- every committed relationship points at records that exist on Main or are in
  the same commit;
- committed tables are valid;
- nothing on Main conflicts with the commit (see below);
- the branch's identity resolution builds on Main's current resolution (see
  [Identity resolution on a branch](#identity-resolution-on-a-branch)).

Lodge keeps these checks current as you commit, so the check at merge time
usually only looks at what changed since your last commit.

## Conflicts

A conflict means Main and the branch disagree about the same thing. Lodge
reports three kinds:

- **Already in Main.** Main already has the same content. Lodge skips these for
  you; they need no action.
- **Name taken in Main.** Something you created on the branch has a name Main
  already uses. Rename or remove it on the branch.
- **Main changed.** Someone changed a record on Main after your branch copied
  it. Rebase the branch (below) so your edit is applied on top of Main's
  current version.

Each conflict names the change that causes it, so you can unstage or revert
just that change instead of the whole commit.

## Rebase

When Main moved underneath your edits, **Resolve changes** rebases them: it
replays each of your edits on top of Main's current version, one field at a
time.

- A field only Main changed takes Main's new value.
- A field only the branch changed keeps your value.
- A field both sides changed differently is shown to you as a conflict. Lodge
  never picks a side silently. You choose, per change, whether the branch's or
  Main's value wins.

Rebased changes return to modified. Review them, then stage and commit again
before merging. Main and your earlier commits are not changed by a rebase.

## Merge

Merge publishes the **latest commit** to Main in one step. Until the final step,
Main does not see any of it; when that step completes, all of the commit's
changes appear on Main together. If a merge fails or is cancelled before that
point, the branch is handed back exactly as it was.

- **Only committed work is merged.** Anything untracked, modified, staged but
  not committed, or excluded stays behind. Lodge sets it aside with the merged
  branch rather than deleting it, but it does not reach Main, and the merged
  branch is read-only, so you cannot keep working on it there. Commit
  everything you want on Main before you merge.
- Records the branch changed land on the same records on Main, keeping their
  IDs, so links, apps, and lineage that point at them keep working.
- Where the branch wrote a value for a fact on a record that already existed
  on Main (for example a newer measurement or profile), the branch's value
  wins. New evidence is added alongside Main's rather than replacing it. The
  review lists which kinds of facts this affects before you merge.
- The merged branch stays in the branch list, read-only, with its commits and
  change history, for review and audit. It is not deleted automatically.

### Merging from the API

An agent or integration working through the API can commit on a branch but,
by default, cannot merge it: an operator runs **Check & merge** in Lodge. An
administrator can allow a specific API key to merge by granting it the
`merge:branches` permission, off by default, in **Admin > API Keys** (the
**Merge to Main** checkbox on the key's row, or at issuance). Only an
administrator signed in to Lodge can grant it; a key cannot grant it to itself.

A key with the permission starts exactly the same Check & merge as the button:
the same readiness checks, which refuse a conflicting or failing branch, the
same merge, the same merge verification and alerting. It can merge only
branches in projects the key is allowed to reach and where its owner can edit
branches, never in another tenant. Only one merge of a branch runs at a time;
asking again while it runs joins the same run. The merge run and its audit
trail name both the key and the user who owns it. A key without the
permission gets a refusal that tells the agent to hand the branch to an
operator. The same holds for work the key starts or writes inside Lodge, such
as a chat, a goal, an agent task, or a pipeline or rule it edited, even when
a schedule runs it later: Lodge's own agent will not merge for
it unless the key has the permission. Removing the checkbox takes effect on the
key's next request and on that work's next merge attempt.

### Merge verification

Right after every merge, Lodge checks that Main shows what the branch showed.
Before the merge makes its changes visible, it reads a sample of the committed
records as the branch shows them (up to 200 records, favouring ones you
edited, merged duplicates, records with relationships from tables and records
with time series, plus committed tables and files and the Library's counts).
Once the merge is on Main, it reads the same records on Main and compares
their details, relationships, time series, merged names and search results,
and checks that nothing on Main points at a record Main cannot see. The
result appears on the branch's Changes pane:

- **Merge verified.** Every checked record reads the same on Main as it did on
  the branch. Nothing to do.
- **Merge differences found.** Something reads differently on Main. The merge
  is kept and nothing is undone; **Show differences** lists each one, for
  example a relationship total that changed or a record Main cannot find.
  Changes that were not committed or did not merge are set aside with the
  merged branch, and the banner says how many, because they can explain a
  difference: the branch showed them and Main does not. For anything else,
  do not merge the branch again; send the listed differences to your Lodge
  administrator.
- **Merge not verified.** The check could not finish (for example the merge
  was resumed after an interruption). The merge itself completed; if Main
  looks wrong, report it with the branch name.

The check reads a sample, not every record, so "Merge verified" means the
sampled records matched. It runs after Main already shows the merge, except
for the branch read, which is bounded to a few seconds.

## Identity resolution on a branch

You can run identity resolution (deduplication) on a branch. Its merge
decisions stay on the branch and become Main's when the branch merges.

Main has one line of resolution decisions, so a branch's resolution can only
merge if it builds on Main's current one. If Main has run resolution again
since the point your branch's resolution started from, readiness fails and asks
you to run resolution again on the branch. The new run starts from Main's
current decisions, and the merge can proceed. Merging anyway would throw away
one side's decisions. A branch that never ran resolution is not affected.

Readiness also fails when an uncommitted entity on the branch has other
records resolved into it. Commit or discard that entity, or run resolution
again, so Main never points duplicates at a record it cannot see.

## After a merge

**Background compaction.** A merge makes the branch's data part of Main
without rewriting it. Afterwards, Lodge gradually folds that data into Main's
own storage in the background, using only a limited share of database capacity
so the project stays responsive. Main shows the same data before, during, and
after compaction, and nothing waits for it. For a very large branch it can take
days. When it finishes, the branch's temporary working records, such as its run
logs and caches, are cleared; its commits and change history remain.

**Freshness badges.** "Last materialized" and the stale badge on Main show what
they showed on the branch: a merge copies each merged asset's materialization
history to Main and is not itself a materialization. Two cases differ:

- If Main refreshed one of the asset's inputs after the branch last ran it, the
  asset shows as stale on Main until it runs again.
- An existing table-to-ontology mapping you edited on a branch runs in full the
  next time it runs on Main, because the branch's runs of it are not carried
  over to Main's version. A mapping you created on the branch continues
  incrementally from the branch's last run.

## Best practices

**Use branches for edits, reviews, experiments, and moderate data changes.**
Ontology changes, new mappings, app and pipeline work, corrections, and data
loads of a manageable size are what branches are for. Anything that should be
reviewed before others rely on it belongs on a branch.

**Don't run massive ingests or full re-materializations of large tables on a
branch.** Run them on Main as a normal materialization, or split them into
smaller batches. Branch data is written twice: once on the branch, then again
when Main takes it over during compaction. Merges of very large branches are
also slow, and committing and checking millions of changes takes time before
the merge can start. A full re-run of an existing Main mapping on a branch is
repeated on Main after the merge anyway (see
[After a merge](#after-a-merge)).

**Commit before merging.** Only committed work reaches Main. Review the
Changes list before you press **Check & merge**, and commit or deliberately
leave behind everything still untracked, modified, or staged.

**Merge often.** Short-lived branches have fewer conflicts, rebase quickly,
never fall behind Main's identity resolution, and merge in minutes. A branch
that lives for weeks collects conflicts and grows large.
