---
title: Connect your data
description: Bring files and connected systems into your Lodge project.
---

import AnnotatedScreenshot from '@site/src/components/AnnotatedScreenshot';
import VideoEmbed from '@site/src/components/VideoEmbed';

# Connect your data

Bring your team's information into a project by uploading files in **Library** or connecting a system in **Connections**. Your AI helper can help you identify what it needs; you handle any sign-in or credentials yourself.

## Browse connectors

Open **Connections** in the project navigation. **In this project** shows the connections available to the project. Choose **Browse all** to search connectors or browse them by category. Each connector describes what it can do and how it signs in.

<AnnotatedScreenshot
  src="/img/getting-started/connections-current.png?v=25274241abf6"
  alt="The Connections page showing the connector catalog and search."
  caption="Select the image to open it full size."
  callouts={[]}
/>

Select a connector to see what it can read or change. The [integration directory](https://lodgelabs.ai/integrations/) has a public page for each connector with the same facts: what it reads, how sign-in and setup work, what it can write back, and the apps built on it.

Review the access options and follow the steps shown for that system. Some systems use a provider sign-in; others need a key or password, or no sign-in at all. If a provider's sign-in has not been set up for your organization, an administrator may need to set it up first.

Choose who can use a connected account and review any changes you allow. Enter credentials only in Lodge's own forms or the provider's sign-in page, never in chat. See [Connecting accounts and choosing access](../connectors/account-access.md) for details.

## Link your email

<VideoEmbed src="rwMU4Dw_AKw" title="How to link your email" caption="A short how-to video. The steps are written out here too." />

In **Connections**, choose **Gmail**, select who may use the account, and select the Gmail sign-in button. Reading mail
is always on. Select **Send email** only when this account should also send messages, because sending stays off until
you do. Sign-in opens Google's own page, so Lodge never sees your Google password.

## Connect Google Drive

<VideoEmbed src="TO7iVPc6Oyw" title="How to connect Google Drive" caption="A short how-to video. The steps are written out here too." />

In **Connections**, choose **Google Drive**, select who may use the account, and select the Google Drive sign-in
button. After Google's sign-in, choose a folder or **Everything in this drive**, then review and connect. Lodge brings
in only the files in the drive or folder you choose.

## Use your connection

Return to **In this project** to find and manage connections. The available data and refresh behavior depend on the connector and its settings. Check the connection and its results before relying on an update. If a connection needs attention, use the controls shown on that connection to review its status and access.

To replace a saved key or password, open the connection and choose its credentials control. Enter the new value and select **Save and test**. Lodge does not show saved secrets again; fields you leave empty keep their saved values. For a provider sign-in, follow the reconnect prompt instead.

To stop using a source in this project, open it and choose **Remove**. Disconnecting or deleting a login is a separate action; review the confirmation to see which connections it affects.

To work with a file instead, open **Library**, select **New**, and choose **Upload files**. For an example using four files, follow [Build Logistics Control](./guided-walkthrough.md).
