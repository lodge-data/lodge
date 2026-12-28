---
title: "Lesson 10: Decide who sees what"
description: Add people to a project with the right role, invite outside guests, review access changes your AI drafts, and check or view exactly what someone can see, in Lodge and from your AI.
---

import Screenshot from '@site/src/components/Screenshot';
import VideoEmbed from '@site/src/components/VideoEmbed';

# Lesson 10: Decide who sees what

<VideoEmbed src="qQk7Hrzgs7Y" title="Lesson 10: Decide who sees what" caption="Watch the lesson, or read it step by step below." />

Everything in this course runs under one set of access rules. A record shows
up in the Data Map, in an app, in a published link and in your AI's answers
only for people allowed to see it. This lesson is where you set those rules
and check them.

## In Lodge

### Members and roles

Open **Members** in the project navigation. Everyone with access to the
project is listed with a role:

| Role | What they can do |
| --- | --- |
| Viewer | Read the project's data and use its apps |
| Editor | Everything a viewer can do, plus change data, work on branches and propose actions |
| Admin | Everything an editor can do, plus change the project's setup and decide who has access |

<Screenshot id="project-members" caption="Maya is the owner, Theo an editor and Rosa a viewer." />

Select **Add member**, search for a colleague by name or enter an email to
invite someone new, and choose their **Role**.

<Screenshot id="add-member" caption="Add a colleague and choose their role." />

The invite step in Setup offers **Member** and **Admin**. A member there is a
viewer here. Come to Members to make someone an editor.

### Guests from outside your organization

A **guest** is a person outside your organization, known to Lodge by email.
A guest uses no seat and can open only the apps you send them. Open **Admin**,
then **Access**, then **Guests**.

<Screenshot id="admin-guests" caption="Jordan Lee, a dispatcher at an outside carrier, invited as a guest." />

Select **+** to invite a guest. Enter their email and name, and choose the app
to email them a sign-in link for.

<Screenshot id="invite-guest" caption="Inviting a guest and sending their first sign-in link happen in one step." />

Select a guest to see their status and when they last signed in. From there
you can send a fresh sign-in link or suspend them.

<Screenshot id="guest-inspector" caption="A guest's details, with buttons to send a sign-in link or suspend them." />

[Publish an app to people outside your organization](../recipes/publish-app-to-outside-people.md)
shows how to link a guest to the records they may see.

### Access changes your AI drafts

Maya asked her AI to let Rosa edit the project. The AI cannot change access.
It drafts an **access change**, and a person approves it. Drafts appear in
**Admin**, **Access control**, **Who sees what**, and as a card on the Setup
page.

<Screenshot id="access-change-review" caption="The AI's draft: what it changes, who sees a different set of records, and Approve or Reject." />

Read **Who sees what** before you approve. It says whose view of the records
changes. Making Rosa an editor changes what she can do, not what she can see,
so no one's set of records changes. After approval, the change can be
reverted from the same place.

### Check before you trust

**Check access** answers one question: can this person open this record, and
if not, why not. Pick the person and the record and select **Check**.

<Screenshot id="access-check" caption="Check whether one person can open one record." />

<VideoEmbed src="qJ0YjI3YxuE" title="How to view Lodge as someone else" caption="A short how-to video. The steps are written out here too." />

**View as** goes further. Save the people you check often as **personas**,
then select **View as** to see the project exactly as they would. Viewing is
read only, and every request you make while viewing is recorded under
**Sessions**. To check changes before they go live, choose a branch in the blue
strip.

<Screenshot id="view-as" caption="Rosa saved as a persona. View as opens the project with exactly her access." />

## From your AI

Your AI can read and draft access, never grant it.

> Who can see the delivery exceptions in Supply operations?

Your AI calls `start_who_sees_what`, which works it out in the background,
then `get_who_sees_what` for the result, and answers person by person.

> Draft an access change that lets Rosa Diaz edit Supply operations, because
> she runs the Austin plant and needs to update exceptions herself.

It calls `get_access_setup` to find Rosa and the Editor role,
`validate_access_change` to check the draft against the same rules approval
uses, then `draft_access_change`. The draft waits for a person. The AI tells
you where to approve it.

> Has my access change for Rosa been approved?

It calls `get_access_change` and reports whether it is waiting, approved or
rejected.

Inviting guests also stays with you, in **Admin**, **Guests**, so a person
always decides who from outside the organization gets in.

## What you learned

- **Viewer**, **Editor** and **Admin** set what each member can do.
- **Guests** reach only the apps you send them, with no seat.
- Your AI drafts **access changes**. A person approves them.
- **Check access** and **View as** show exactly what someone can see.

That is the course. For anything it did not cover, start from the
[Lodge documentation](../README.md).
