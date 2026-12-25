---
title: Walkthroughs
description: Build one complete, realistic Lodge example end to end with the built-in agent, starting from downloadable data.
---

# Walkthroughs

Each walkthrough builds one complete example in your own project. You download a small set of fictional source files,
upload them, and ask Lodge's built-in agent to plan and build the Data Map, the governed actions, and an app. Then you
check the result against numbers the walkthrough gives you, so you know the build is right before you rely on it.

| Walkthrough | Who it is for | What you build |
| --- | --- | --- |
| [SIOP review for manufacturers](./siop-review.md) | Planning, finance, and operations teams at manufacturers, and the consultants who run SIOP for them | A monthly review that reconciles the sales forecast, finance budget, and plant build plan, recalculates safety stock from current demand, and shows the cash tied up in stale settings |
| [Logistics Control](../getting-started/guided-walkthrough.md) | Supply chain and logistics teams | A delivery-alert app with road routes and a reversible recovery action |

## What every walkthrough needs

- A Lodge project you can edit. [Create a free workspace](../getting-started/create-free-workspace.md) if you do not
  have one.
- An AI model for the built-in agent. Pick it from the model menu under the chat box. The SIOP walkthrough was verified
  with **GPT-6.1 Terra (Azure)**.
- About an hour. Most of it is the agent building while you watch.

## How to get a good result

- Paste the walkthrough's prompt as written. It tells the agent to plan first and to change nothing until you approve.
- Read the plan before you approve it. Each walkthrough lists what the plan must contain.
- Check the numbers. Each walkthrough has a table of values the finished app must show. If a value differs, tell the
  agent which one and ask it to find the cause before you continue.
