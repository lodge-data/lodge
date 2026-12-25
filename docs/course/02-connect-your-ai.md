---
title: "Lesson 2: Connect your AI"
description: Connect Claude.ai, ChatGPT, Gemini or a coding agent to a Lodge project, approve what it may do, and answer the questions it asks you.
---

import Screenshot from '@site/src/components/Screenshot';
import VideoEmbed from '@site/src/components/VideoEmbed';

# Lesson 2: Connect your AI

<VideoEmbed src="5JP3BAgskLo" title="Lesson 2: Connect your AI" caption="Watch the lesson, or read it step by step below." />

Maya does most of her setup by talking to her own AI. Lodge is an MCP server,
so any assistant that supports remote MCP servers can connect to it. Once
connected, the AI works as Maya, with her permissions. It can never do more
than she can do herself.

This lesson is the one place where the clicks come first: you connect the AI
in Lodge, then it can do the rest.

## In Lodge

### Write your goal, then pick your AI

Open **Setup** in the project navigation. Step 1 asks what you want to do.
Maya wrote: "Cut late deliveries to the Austin and Detroit plants in half this
quarter." Every AI option starts from that goal.

Open step 2, **Pick your AI**. For Claude.ai, ChatGPT or Gemini, copy the
**Lodge server address** and add it to your assistant as a custom connector.
The address ends in `/api/mcp`.

<Screenshot id="setup-pick-your-ai" caption="For a chat assistant, copy the Lodge server address and add it as a custom connector." />

For a coding agent such as Claude Code, select **Create key and instructions**.
Lodge creates a key for this project only and shows a block to paste into a
terminal. It shows the key once.

<Screenshot id="setup-coding-agent" caption="A coding agent gets a key that works only in this project, plus a starter prompt." />

[Use your own AI](../getting-started/use-your-own-ai.md) has the exact steps
for each assistant.

### Approve what it may do

When an AI connects by signing in, Lodge shows its own approval screen. It
lists every permission the AI asks for, all checked. Clear any you do not
want. Open **Advanced** and select **Limit this connection to one project** to
keep the AI inside one project.

<Screenshot id="oauth-consent" caption="Lodge's approval screen. The AI gets no more than you can do, and you can narrow it further." />

Select **Approve** if you started the connection, or **Deny** if you did not.

### Answer the AI's questions

Your AI cannot decide things that are yours to decide. When it needs you, it
posts a question card. Cards appear under **Waiting on you** on the Setup page
and in your notifications. Only a signed-in person can answer one.

<Screenshot id="decision-card" caption="Maya's AI asks which delivery exceptions to watch first. Only Maya can send the answer." />

The access change above the question is from Lesson 10. Your AI drafts it, and
a person approves it.

### See and revoke keys

Keys created from Setup are listed under **Admin**, **API Keys**, with the
project each one is limited to. Revoke a key here when you no longer need it.
Keys from Setup expire after 30 days.

<Screenshot id="api-keys" caption="The Setup agent's key, limited to Supply operations." />

## From your AI

With a coding agent and a key, connect from a terminal:

```bash
claude mcp add --transport http lodge <your-lodge-address>/api/mcp --header "Authorization: Bearer <your-key>"
```

To sign in instead of using a key, leave out `--header`, start Claude Code,
type `/mcp`, choose **lodge** and sign in. You see the approval screen above.

Then try:

> Read my setup progress for Supply operations and tell me what is left.

Your AI calls `get_project_setup` and reports each step and whether it is done.

> Ask me which delivery exceptions I want you to watch first: critical only,
> critical and high, or every open exception.

It calls `create_input_request` with those three options. The card in the
screenshot above is the result. When Maya answers in Lodge, the AI reads her
answer with `get_input_request`.

## What your AI cannot do

- Answer its own question cards, approve an action run, or approve an access
  change. Those are for signed-in people.
- See passwords you type into a connection form.
- Open a project you cannot open, or any project other than the one you
  limited it to.

## What you learned

- Connect any MCP assistant with the address that ends in `/api/mcp`.
- The AI acts as you. You can narrow it, never widen it.
- Decisions stay with people. The AI asks, you answer in Lodge.

Next: [Lesson 3: Bring data in](./03-bring-data-in.md).
