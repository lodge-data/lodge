---
title: Set up Lodge
description: Follow Lodge's guided setup from a one-sentence goal to a live app on your real data, with your team invited.
---

import AnnotatedScreenshot from '@site/src/components/AnnotatedScreenshot';

# Set up Lodge

Guided setup takes you from "here is what I want to get done" to an app that runs on your real data, with your team
signed in. You pick the AI that does the building. You answer a few questions along the way. Lodge handles the parts
that have to be right in production: who can see what, where the app runs, and where every number came from.

Open your project and select **Setup** in the project navigation. The page shows how many of the five steps are done.
**Setup** remains available so you can return to questions and setup details.

<AnnotatedScreenshot
  src="/img/getting-started/setup-project.png?v=d8db63179915"
  alt="The Setup page with Pick your AI open and Claude.ai or ChatGPT selected."
  caption="Choose Claude.ai or ChatGPT under Pick your AI. This screenshot uses a local example; copy the server address from your own Setup page."
  callouts={[]}
/>

If you already use Claude or ChatGPT, connect it to Lodge with MCP in **Pick your AI** and use that assistant to build
your project. You can use Lodge's built-in agent instead. Follow [Use your own AI](./use-your-own-ai.md) for the
connection steps.

The first time you open a project, Lodge walks you through it: connect your AI, then say what you want. The building
happens in Lodge itself. If you use the AI inside Lodge, with your own files or with sample orders, you land in its chat
and the app opens next to it. If you use your own AI, you send it one message and Lodge shows you around while it works.
A pop-up in the corner tells you when it needs an answer or has something to open. Select **Finish later** to leave, and
**Walk me through it** on the Setup page to come back.
**Take the tour** in your profile menu shows you around Lodge at any time.

## The five steps

| Step | What you do | What it means |
| --- | --- | --- |
| 1. Say what you want to do | Write your goal in a sentence or two. | Your AI starts from this. If you gave a goal when you signed up, it is already filled in. |
| 2. Pick your AI | Choose who does the building. | See [Use your own AI](./use-your-own-ai.md). |
| 3. Add your data | Upload files to the Library, connect an app you already use, or ask your AI to bring the data in. | See [Connect your data](./connect-your-data.md). |
| 4. Build your first app | Get a working app on top of your data. | Your AI builds it. You review it from your project home. |
| 5. Invite your team | Add the people who will use it. | See [Invite your team](./invite-your-team.md). |


Steps 1, 2, and 5 you do yourself on the setup page. Step 3 you can do yourself or hand to your AI, and step 4 is done
by your AI. Whenever it needs a
decision from you, it sends a question to Lodge and waits. See [Decisions and notifications](./decisions-and-notifications.md).

Lodge marks a step done from what actually exists in your project, not from a checkbox:

- Step 1 is done when your goal is saved.
- Step 2 is done when you have connected an AI yourself: you have talked to the built-in agent in this project, created
  a coding-agent key for it, or signed in to Lodge from Claude.ai or ChatGPT. This step is yours alone. A teammate
  connecting their AI does not complete it for you.
- Step 3 is done when the project has at least one active connection, or a document, file, table, video or spreadsheet in the
  Library.
- Step 4 is done when the project has at least one app.
- Step 5 is done when at least one other person has access, besides you.

Organizing your data is not a step. Once your data is in, your AI sorts it into the Data Map: the kinds of things your
business tracks, such as customers, orders, or machines, and how they link. When the Data Map has its first kind, the
setup page shows it as unlocked.


The checklist tracks these milestones. It does not verify that your app has
the data it needs or that scheduled refreshes work; check those results with
your AI before treating the app as ready.

## How long it takes

You spend your time on the goal, the choice of AI, and the questions your AI asks. The rest happens while your AI
works. The total depends mostly on how many systems you connect and how tidy your data is. Each step is saved as soon
as you finish it, so you can stop and come back.

## What you end up with

- **An app on your real data.** It is live, hosted by Lodge, and fed by the systems you connected. It is not a demo.
- **Your team in, with the right access.** Each person has a member or admin role. Lodge enforces it, no matter which
  AI built the app.
- **Every number traceable.** From any value in the app you can follow it back to the source record it came from.

## Before you start

- You need a Lodge project. See [Create a free workspace](./create-free-workspace.md) if you do not have one.
- Choosing a coding agent needs an admin who can manage API keys. Inviting people needs an admin who can manage users.
  If you are not one, the setup page tells you which step to hand to an admin.
- Never type a password or key into a chat with an AI. When a system needs credentials, Lodge shows its own form.
