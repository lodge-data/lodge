---
title: "Lesson 7: Automate the routine"
description: Define the actions people take on records, require approval where it matters, let automations propose actions, and run pipelines on a schedule, in Lodge and from your AI.
---

import Screenshot from '@site/src/components/Screenshot';
import VideoEmbed from '@site/src/components/VideoEmbed';

# Lesson 7: Automate the routine

<VideoEmbed src="uXyzk3F769o" title="Lesson 7: Automate the routine" caption="Watch the lesson, or read it step by step below." />

Every morning Maya checks for stalled delivery exceptions and decides what to
do about each one. Lodge can do the checking for her and bring her only the
decisions. This lesson uses three tools:

- An **action** is something a person or an automation can do to a record,
  such as rerouting a shipment. It moves the record from one state to another
  and records who did it.
- An **automation** watches records and proposes or runs an action when a
  condition holds, such as an exception stuck in Needs review for a day.
- A **pipeline** runs a series of steps, on a schedule or on demand, such as
  finding open exceptions and sending a digest.

## In Lodge

### Actions

Open **Data Map**, then **Operate**, then **Actions**. Each action names the
kind of record it acts on, the state change it makes, and the records it
updates. The four actions below Expedite by air freight came with the starter.
The Logistics Control app's buttons run them, as Lesson 8 shows.

<Screenshot id="actions-list" caption="Maya added Expedite by air freight, which moves an exception from Needs review to Investigating." />

Select **New action** to add one, or **Edit** to change one. An action can
**require approval**. Then a run waits until an approver says yes. Maya's air
freight action costs money, so it requires approval.

### Automations

**Automations** lists the rules that propose actions. Maya's rule proposes
Expedite by air freight for any exception that has sat in Needs review for a
day.

<Screenshot id="automations-list" caption="A new automation starts off. Nothing happens until someone selects Arm." />

An automation does nothing until someone selects **Arm**. Read what it will do
first. When it fires, it proposes the action, and an action that requires
approval still waits for a person.

### Approvals

When someone proposes a run of an action that requires approval, approvers get
a notification. Selecting it opens **Approvals**, with **Approve & run** and
**Reject** for each run.

<Screenshot id="approvals-queue" caption="Theo proposed expediting EXC-1064 by air freight. Maya decides." />

Approving and rejecting are for signed-in people only. No AI and no API key can
approve a run.

### Pipelines

A pipeline is a canvas of steps. Create one from **Library** with **New**, then
**Pipeline**. Select **Add step** to add work, and connect steps so each one
uses the result of the one before.

<Screenshot id="pipeline-canvas" caption="The Morning exception digest finds open delivery exceptions and sends the team a digest in Lodge." />

[Pipelines](../capabilities/automation.md) covers triggers, schedules, run
history and failures.

## From your AI

> Add an action to Supply operations called "Expedite by air freight" for
> delivery exceptions. It moves an exception from Needs review to
> Investigating, sets the owner to "Air freight desk", and requires approval.

Your AI calls `create_operation_type` with the state change, the effect and
the approval requirement.

> Propose expediting EXC-1064 by air freight.

It calls `create_operation_run`. Because the action requires approval, the run
waits, and Lodge notifies the approvers. Your AI tells you the run is waiting.
It cannot approve it.

> Add an automation that proposes Expedite by air freight for any delivery
> exception that stays in Needs review for a day. Leave it off.

It calls `create_operational_rule`. Automations start off. When you are ready,
arm it yourself in Lodge, or ask your AI to, which calls
`set_operational_rule_enabled` if your role allows it.

> Build a pipeline that finds open delivery exceptions and sends the team a
> digest in Lodge, then run it once.

It calls `create_pipeline_definition` with the two steps, then
`start_pipeline_run`, and follows the run with `get_pipeline_run`.

## What you learned

- **Actions** change records and record who did it. Some require approval.
- **Automations** start off and propose actions once armed.
- **Pipelines** chain steps and run on a schedule or on demand.
- Approving is for people. Your AI can propose, never approve.

Next: [Lesson 8: Build an app](./08-build-an-app.md).
