---
title: "Lesson 9: Publish and share"
description: Publish one saved revision of an app at its own link, choose who can open it, and republish when the app changes, in Lodge and from your AI.
---

import Screenshot from '@site/src/components/Screenshot';
import VideoEmbed from '@site/src/components/VideoEmbed';

# Lesson 9: Publish and share

<VideoEmbed src="2woUJu-jQ4c" title="Lesson 9: Publish and share" caption="Watch the lesson, or read it step by step below." />

Jordan Lee is a dispatcher at an outside carrier. Maya wants Jordan to see the
alert queue and the map, without a Lodge seat and without seeing anything else
in the project. She publishes the app.

A **published app** is one saved revision of an app at its own link. An
**audience** decides who can open that link. Publishing never shows more than
the app shows, and never more than a viewer of the project with no clearances
could see.

## In Lodge

### Start publishing

Open the app and select **Publish publicly**, the globe button in the toolbar.

<Screenshot id="publish-control" caption="Publish publicly sits in the app toolbar." />

### Choose who can use it

The first step picks the audience:

| Audience | Who can open the link |
| --- | --- |
| Signed-in users of your app | People who sign in through your own sign-in provider, such as Auth0 or Clerk |
| People in your organization, signed in to Lodge | Your colleagues, each seeing what their own access allows |
| Guests you invite, signed in by an emailed link | Only people you add as guests, by email |
| Anyone with the link | Anyone, without signing in |

Maya picks **Guests you invite, signed in by an emailed link**.

<Screenshot id="publish-who-can-use-it" caption="Guests you invite: only the people Maya adds can get in." />

### Read what visitors can see

**What visitors can see** spells out the limits. For guests and anonymous
visitors, the app reads the project as a viewer with no clearances. Nothing
marked for restricted or no-public use is shown. Visits count toward your
request allowance, and you can revoke the link at any time.

<Screenshot id="publish-visitors-can-see" caption="What visitors can see, before anything is published." />

### Add source projects, if any

If the app also reads another project, add it under **Source projects**. That
project's owners must approve before the app can read it. Logistics Control
reads only Supply operations, so Maya leaves Carrier contracts unchecked.

<Screenshot id="publish-source-projects" caption="Another project can be a source only once its owners approve." />

### Review and publish

**Review** names the saved revision Lodge will publish. Select **Publish**.

<Screenshot id="publish-review" caption="Lodge builds the saved revision and publishes it at a new link." />

The **Public link** dialog shows the link, the revision it serves, and
**Change access**, **Revoke** and **Republish**.

<Screenshot id="public-link" caption="The published link. Copy it, change who can open it, or revoke it." />

Someone who opens the link without being signed in sees a sign-in page, not
the app.

<Screenshot id="guest-sign-in" caption="The published app asks a visitor to sign in before showing any data." />

Lesson 10 invites Jordan as a guest, which sends the sign-in link.

### Republish when the app changes

Saving the app again does not change what the link serves. The Public link
dialog then says the saved app is at a newer revision. Select **Republish
revision** when you want visitors to get it.

<Screenshot id="public-link-stale" caption="The link still serves the published revision until Maya republishes." />

[Publish an app to people outside your organization](../recipes/publish-app-to-outside-people.md)
covers the guest audience in depth.

## From your AI

Publishing needs the permission to manage your organization's integrations.
Your AI has it only if you do.

> Who can open the published Logistics Control app right now?

Your AI calls `get_app_publication` and `get_app_publication_access` and
answers with the revision, the audience and the link.

> Publish the current revision of Logistics Control for guests I invite.

It calls `update_app_publication_access` for the audience, then
`start_app_publication_build` to build the saved revision,
`get_app_publication_build` until the build is done, and
`publish_app_publication_build`.

> Could jordan.lee@carrier.test open the published app?

It calls `test_app_publication_access`, which answers for that person and says
why.

## What you learned

- Publishing serves one saved **revision** at its own link.
- The **audience** decides who can open it. Visitors never see more than a
  viewer with no clearances.
- Later saves are not public until you **Republish**.
- Your AI can check, publish and test access, with your permissions.

Next: [Lesson 10: Decide who sees what](./10-decide-who-sees-what.md).
