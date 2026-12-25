---
title: Decisions and notifications
description: How your AI asks you for input in Lodge, where the question cards appear, and what each kind of card means.
---

import VideoEmbed from '@site/src/components/VideoEmbed';

# Decisions and notifications

Your AI does the building. You make the calls. Whenever it needs a person, whether to pick between options, confirm a
change, connect a system, or invite someone, it posts a question card in Lodge and waits for you. It does not guess.

Whichever AI you use, the cards look the same. Each card shows who asked: **Asked by Lodge's agent**, **Asked by your
coding agent**, **Asked by your AI assistant**, or **Asked in Lodge**.

## Where cards appear

- **The notification bell.** When a card is waiting, the bell shows a notification such as *needs your input*, with the
  card's title. Selecting it takes you to that card, highlighted, on the setup page.
- **The setup page.** Open **Setup** in the project navigation. Cards waiting on you are listed at the top under **Waiting on
  you**, with a count. The page checks for new cards every 15 seconds while it is open.
- **Project home.** Until setup is complete, a line shows how many steps are done and how many questions are waiting,
  with a **Finish setup** link.

Project admins and the person whose AI asked are notified. If a notification points to a card that someone else
already answered, the page tells you so.

## What you can do with a card

Project admins can answer any card. The person whose AI asked can answer their own cards. Members can see cards but
cannot answer them.

Every card has a **Dismiss** button. Dismissing tells the AI you do not want to answer. Answers are sent from your own
signed-in session. Your AI cannot answer for you.

## The card types

### Choose

A short list of options, sometimes with one already selected as the suggested answer. Select one and then **Send
answer**.

### Confirm

Your AI shows what it plans to do, often with a small table of examples, such as how it plans to combine two customer
lists. Check the examples. Select **Confirm** to go ahead or **Decline** to say no.

### Free text

A box for an answer in your own words, such as a name or an explanation. Type it and select **Send answer**.

### Connect

Your AI needs a system connected, such as your accounting software or a database. The card shows the system and a
**Connect** button. It opens Lodge's own connection form. After you connect, the card is answered for you. See
[Connect your data](./connect-your-data.md).

### Invite

Your AI suggests inviting someone, often with their email and a role filled in. Check them, then select **Invite**.
Only an admin who can manage users can send invitations. If you are not one, the card says so and an admin needs to
answer it. See [Invite your team](./invite-your-team.md).

## Credentials never go in chat

Passwords, API keys, and tokens are entered only in Lodge's own connection form. Your AI is told to use a Connect card
instead of asking you for credentials. If an AI ever asks you to paste a password or key into a chat, do not. Say no
and ask it to send a Connect card.

## Choose your notifications

<VideoEmbed src="kpXdb6CuXss" title="How to choose your notifications" caption="A short how-to video. The steps are written out here too." />

Open the user menu at the top right and select **Notification settings**.

- Under **Across all projects**, clear a box to stop that kind of notification in the app, by email and in
  Slack, then select **Save notification settings**.
- Select **Add project subscription** to choose a project, and optionally one asset, the activity that
  notifies you, and how it reaches you.

Mentions, decision cards and sign-in requests reach you without a subscription.
