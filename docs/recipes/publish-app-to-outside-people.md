---
title: Publish an app to people outside your organization
description: Share one Lodge app with customers, carriers, or partners who have no Lodge account, and control exactly who can open it.
---

import VideoEmbed from '@site/src/components/VideoEmbed';

import Screenshot from '@site/src/components/Screenshot';

# Publish an app to people outside your organization

<VideoEmbed src="6SLzX12VPnk" title="How to publish an app and share it" caption="A short how-to video. The steps are written out here too." />

Use this when people who should not have a Lodge seat need to use one app. A
carrier's dispatcher, a customer, or a supplier can open the app from a link
you send them. They never see the rest of your project or the rest of Lodge.

The example below publishes Logistics Control for Jordan Lee, a dispatcher at
an outside carrier. It uses the world from the
[Logistics Control tutorial](../getting-started/guided-walkthrough.md).

## What you need

- **Permission to publish the app.** You need to be able to change the app and
  manage your organization's integrations. If you cannot, the publish button
  does not appear. Ask an organization admin.
- **Permission to invite guests.** Inviting guests is part of user management
  for your organization.
- **An email sender for your organization.** Lodge emails each guest a sign-in
  link. If no sender is set up, Lodge says "Email delivery is not configured".
  See [Email delivery](../email-delivery.md).

## The idea in one paragraph

A **published app** is one saved revision of an app at its own link. An
**audience** decides who can open that link. With the audience **Guests you
invite, signed in by an emailed link**, only people you added as **guests**
can get in. A guest is a person outside your organization, known to Lodge by
email address. A guest is not a member of any project, uses no seat, and
cannot open anything in Lodge except the apps you send them. Inside the app, a
guest reads as themselves and sees only what the app shows. That is never more
than a viewer of the project with no clearances could see, and never anything
marked for restricted or no-public use.

## 1. Open the publish walkthrough

Open the app, then select the globe button in the app toolbar. Its label is
**Publish publicly**.

<Screenshot id="publish-control" caption="The publish button sits in the app toolbar, next to Run." />

## 2. Choose who can use it

Select **Guests you invite, signed in by an emailed link**, then **Continue**.

<Screenshot id="publish-who-can-use-it" caption="Pick the guest audience. The other choices are covered under Other audiences below." />

The next steps explain **What visitors can see** and let you add **Source
projects** if the app reads from another project. For an app that reads only
its own project, leave Source projects empty and continue.

## 3. Review and publish

The **Review** step names the saved revision that will be published. Select
**Publish**.

<Screenshot id="publish-review" caption="Review shows which revision goes live. Saves you make later are not live until you republish." />

Lodge saves the audience first and then publishes. The app is never visible
to a wider audience than you chose, not even for a moment.

## 4. Copy the link

When publishing finishes, the toolbar button becomes **Public link**. Select it
to see the link, the published revision, and the controls you use later.

<Screenshot id="public-link" caption="Copy link, Change access, and Revoke all live in the Public link dialog." />

Anyone can reach the link, but only your guests can get past its sign-in.

<Screenshot id="guest-sign-in" caption="Someone who is not one of your guests sees a sign-in screen and no data." />

## 5. Invite the guest and send their link

1. Open **Admin**, then **Access**, then **Guests**.
2. Select **+** (Invite guest) above the guest list.
3. Enter their **Email** and **Name**.
4. Under **Email a sign-in link for**, choose the app.
5. Select **Send link**.

To add the guest now and send a link later, choose **Do not send yet** and select **Save**. Lodge emails a sign-in link
only when you pick a published app.

<VideoEmbed src="ioqsmQ80BIk" title="How to invite a guest" caption="A short how-to video. The steps are written out here too." />

<Screenshot id="invite-guest" caption="Inviting and sending the first link happen in one step." />

The guest gets an email with a link that signs them in to that app. By default
the link works once and expires after 15 minutes. After signing in, a guest
stays signed in for up to 30 days of inactivity and 90 days in total. To send
a fresh link later, open the guest and choose **Send sign-in link**.

## 6. Narrow what one guest sees

By default every guest of the app sees the same data: what the app shows to a
viewer of the project with no clearances. When a guest must see only the
records that concern them, open the guest in **Admin**, **Access**, **Guests**
and choose **Link guest to record**. The project's grant rules then apply to
that guest through the linked record, for example the carrier record for
Jordan's company. Grant rules are covered in
[Security and governance](../capabilities/governance.md).

## Change or stop access

| You want to | Do this |
| --- | --- |
| Publish your latest changes | **Public link**, then **Republish revision**. Until you do, guests keep the older revision. |
| Switch the audience | **Public link**, then **Change access**. |
| Cut off one person | **Admin**, **Access**, **Guests**, then **Suspend guest** on that person. Their reads stop immediately. |
| Take the app down for everyone | **Public link**, then **Revoke**, then **Revoke link**. The link stops working. |

## Other audiences

- **People in your organization, signed in to Lodge.** For colleagues who
  already have Lodge accounts. Each person sees what their own access allows.
- **Signed-in users of your app.** For apps whose people sign in with your own
  identity provider (Supabase, Auth0, Clerk, Firebase, Cognito, any OpenID
  Connect provider, or your own backend). See [Public apps](../api/public-apps.md).
- **Anyone with the link.** No sign-in. Use this only for data that is meant to
  be public. The app must also be shared in Library before Lodge will publish
  it this way.

## Do it from your AI

A connected assistant can do the publishing for you. It works with your
permissions, so it can publish only what you could publish yourself. See
[Use your own AI](../getting-started/use-your-own-ai.md) to connect one.

> Publish Logistics Control in Supply operations for guests signed in by an
> emailed link. Then show me the public link and the access settings.

The assistant sets the audience with `update_app_publication_access`, builds
the saved revision with `start_app_publication_build` and
`get_app_publication_build`, publishes it with `publish_app_publication_build`,
then calls `get_app_publication_access` to confirm the audience. Inviting the
guest stays with you in **Admin**, **Guests**, so a person always decides who
outside the organization gets in.
