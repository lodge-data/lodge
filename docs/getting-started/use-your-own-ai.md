---
title: Use your own AI
description: Choose Lodge's built-in agent, a coding agent such as Claude Code, or Claude.ai, ChatGPT or Gemini to do your setup, and connect it step by step.
---

import VideoEmbed from '@site/src/components/VideoEmbed';

# Use your own AI

In step 2 of [guided setup](./set-up-lodge.md) you choose which AI does the building. If you already use Claude,
ChatGPT or Gemini, connect it to Lodge over MCP and start there. You can also use Lodge's built-in agent. Each person connects
their own AI: a teammate's connection does not connect yours.

| Option | Choose it when | What you do |
| --- | --- | --- |
| Claude.ai, ChatGPT or Gemini | You already chat with one of them. | Add Lodge as a custom connector. |
| A coding agent such as Claude Code | You or someone on your team already uses a coding agent. | Create a key and paste one block. |
| Lodge's built-in agent | You want to work directly in Lodge. | Select one button. |

You can change your mind. Choosing a different option later does not undo anything already built.

Write your goal in step 1 first. Each option starts from it.

## Claude.ai, ChatGPT or Gemini {#claudeai-or-chatgpt}

You add Lodge once as a custom connector. Then you chat as usual and the assistant can work in your project.

1. On the setup page, open **Pick your AI** and select **Claude.ai, ChatGPT or Gemini**.
2. Copy the **Lodge server address**. It ends in `/api/mcp`.
3. Add it to your assistant:
   - **Claude.ai:** open **Settings**, then **Connectors**, choose **Add custom connector**, and paste the address.
   - **ChatGPT:** on the web, open [Plugins](https://chatgpt.com/plugins), select **+**, then **Add custom MCP server**.
     Name it Lodge, paste the address as the server URL, and select **OAuth**. Review the warning, create the plugin,
     and install it. See [OpenAI's MCP connection guide](https://developers.openai.com/api/docs/guides/custom-mcp-server).
   - **Gemini web:** open **Settings → Connected Apps** (look under **Personal Intelligence** if needed).
     Under **Custom apps**, paste the Lodge server address and choose **Next**. Follow the connection prompts and name the app **Lodge**.
4. When asked, sign in to Lodge and approve access as described [below](#what-you-approve-on-lodges-screen).
5. Back on the setup page, select **I added it**. Lodge checks for your sign-in. If it finds none, the page says so; finish
   step 4 and try again.
6. In your assistant, tell it what you want to do. In ChatGPT or Gemini, type `@` and select **Lodge** in a new chat first.

Gemini currently requires a personal Google Account, age 18+, US availability, English, and activity history enabled.
Work and school accounts are excluded. See [Google's custom app requirements and instructions](https://support.google.com/gemini/answer/17209137?hl=en).
Lodge supports automatic OAuth client registration; you do not need to enter a client ID or secret.

Your plan decides whether you can add Lodge. OpenAI lists custom servers for
[ChatGPT Business, Enterprise and Edu](https://help.openai.com/en/articles/12584461-developer-mode-and-full-mcp-connectors-in-chatgpt-beta).
Claude includes them [on every plan](https://support.claude.com/en/articles/11175166-get-started-with-custom-connectors-using-remote-mcp),
and on Team and Enterprise an owner adds Lodge first. If you do not see the option, use Lodge's built-in agent.

## Lodge's built-in agent

1. On the setup page, open **Pick your AI**.
2. Select **Lodge's built-in agent**.
3. Select **Open the built-in agent**.

The agent opens with your goal as its first message. Step 2 shows as done once you send it a message. When it needs a
decision from you, a question card appears on the setup page. See [Decisions and notifications](./decisions-and-notifications.md).

### When your organization pays its own AI provider

If your organization pays its AI provider directly, an administrator connects the provider before the built-in agent
can run. Select **Open AI settings** wherever Lodge offers it, or go to `/admin/ai`, and select **Connect your AI**.

<VideoEmbed src="7b6l8xCK7rQ" title="How to choose the AI Lodge uses" caption="A short how-to video. The steps are written out here too." />

1. **Chat model**: choose the **Provider** and **Model**, and paste an **API key** from your own provider account.
   Your provider bills you directly.
2. **Search model**: choose the **Embedding model**. Leave its key blank to use the key you entered for the chat
   model. Choose with care, because the search model stays fixed once your documents are indexed.
3. **Review**: select **Test and connect**. Lodge tries each key with a live call before it saves that key.

## A coding agent such as Claude Code

This option needs a workspace admin who can manage API keys. If you are not one, the page says so. Ask an admin to do
this step and send you the block.

1. On the setup page, open **Pick your AI** and select **A coding agent such as Claude Code**.
2. Select **Create key and instructions**.
3. Copy the block that appears. Lodge shows the key only once and it expires after 30 days. The key works only in this
   project.
4. Open a terminal and paste the first two parts of the block. They set three variables (`LODGE_BASE_URL`,
   `LODGE_API_KEY`, `LODGE_PROJECT_ID`) and connect Claude Code to Lodge:

   ```bash
   claude mcp add --transport http lodge <your-lodge-address>/api/mcp --header "Authorization: Bearer <your-key>"
   ```

   The block has your real address and key filled in.
5. Start Claude Code and paste the third part of the block as your first message. It is a starter prompt that includes
   your goal.

The starter prompt tells your agent to read your setup progress, to ask you through Lodge whenever it needs a decision,
and never to ask you for passwords or keys in chat.

### Sign in instead of using a key

If you would rather not handle a key, run the command without the `--header` part:

```bash
claude mcp add --transport http lodge <your-lodge-address>/api/mcp
```

Then start Claude Code, type `/mcp`, choose **lodge**, and sign in. You see the same Lodge approval screen described
below.

### Other coding agents

Any coding agent that can connect to a remote server at `<your-lodge-address>/api/mcp` can use the same address and
key. An agent without that support can follow the starter prompt and call Lodge's public API directly. See
[Drive Lodge from a coding agent](../api/coding-agents.md) and the
[coding-agent operating prompt](../api/coding-agent-prompt.md).

## What you approve on Lodge's screen

When an AI connects by signing in, Lodge shows an approval screen with **Approve** and **Deny**. It says that Lodge
will act as you, with your permissions, across your projects in your organization.

- **Your projects, your permissions.** The AI can open the projects you can open and do what your role allows in each
  one. It can never do more than you can do yourself, and it never reaches another organization.
- **What it will be allowed to do.** The screen lists each permission, all checked. Clear any you do not want. Merging
  a branch into Main is on the list. It works only in projects where your own role lets you merge.
- **Advanced: one project only.** Open **Advanced** and select **Limit this connection to one project** to choose a
  single project. The AI then cannot reach any other project.

When you ask the AI for something, it confirms which project to use, or creates a new one if you ask and your role
allows it.

Approve only if you started the connection. Otherwise select **Deny**. You can revoke an AI's access later, and a key you created from the setup
page stops working when it expires.

## What your AI cannot do

- It cannot answer its own questions. Only you can answer a question card, signed in to Lodge.
- It cannot see passwords you enter into a connection form. Credentials go into Lodge, not into the chat.
- It cannot open a project you cannot open yourself. If you limited the connection to one project, it cannot open
  any other.
