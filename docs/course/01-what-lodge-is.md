---
title: "Lesson 1: What Lodge is"
description: A first look around a Lodge project, its Library and its Data Map, in Lodge and from your own AI.
---

import Screenshot from '@site/src/components/Screenshot';
import VideoEmbed from '@site/src/components/VideoEmbed';

# Lesson 1: What Lodge is

<VideoEmbed src="gCDA0G8oOP8" title="Lesson 1: What Lodge is" caption="Watch the lesson, or read it step by step below." />

The whole course is also one video, [Lodge Operator Training: the full course](https://www.youtube.com/watch?v=5tsWHIbK76c), and a [playlist of all ten lessons](https://www.youtube.com/playlist?list=PLJHwECM7T0FE).

Lodge turns the files and systems your team already has into one connected
picture of your operation, then lets people and AI work on that picture
safely. Every value can be traced to where it came from. Every change can be
tried on a branch before it reaches everyone. Every app you build reads the
same data under the same access rules.

This course follows one team through one project. You can do each lesson by
clicking in Lodge, or by asking your own AI to do it. Each lesson shows both.

## The team and the project

**Supply operations** tracks parts coming from suppliers to two plants, Austin
and Detroit. Its goal is to cut late deliveries to those plants in half this
quarter.

| Person | Role | What they do in the course |
| --- | --- | --- |
| Maya Chen | Owner | Sets the project up, connects her AI, approves changes |
| Theo Park | Editor | Tries changes on a branch and proposes actions |
| Rosa Diaz | Viewer | Runs the Austin plant and reads what the team builds |
| Jordan Lee | Guest | A dispatcher at an outside carrier who uses one app |

The project starts from the Logistics Control starter: four tables of
suppliers, facilities, shipments and delivery exceptions, and an app that
shows the exceptions on a map. See
[Explore Logistics Control](../getting-started/logistics-control.md) for the
starter on its own.

## In Lodge

Open the project. The left side is the project navigation. The **Library** is
where files, tables, apps and pipelines live, in folders like a shared drive.

<Screenshot id="project-library" caption="The Supply operations Library. Every table and app in the project is a file here." />

Open **Data Map**. This is the connected picture. Lodge reads your tables and
documents into records, such as one record per supplier or per delivery
exception, and links them to each other. The overview shows how far that has
come and whether anything needs a person.

<Screenshot id="data-map-overview" caption="The Data Map overview: what came in, what it became, and what needs attention." />

The Data Map has three modes:

- **Explore** to browse the records and their links.
- **Design** to decide which kinds of record exist and where their values come
  from. Lesson 4 covers this.
- **Operate** for the actions people can take on records and the automations
  that take them. Lesson 7 covers this.

## From your AI

Once your AI is connected (Lesson 2), it can do everything in this course
through Lodge's MCP server. It acts as you, with your permissions, and never
more.

Try:

> Which Lodge projects can I open? Then tell me what is in Supply operations.

Your AI calls `list_my_projects`, then `get_project_workspace` for the
project. It comes back with the project's tables, apps and pipelines, the same
list you see in the Library.

> What kinds of records does Supply operations have, and how many of each?

It calls `list_entity_types` and answers with the four kinds: Supplier,
Facility, Shipment and Delivery exception.

## What you learned

- A **project** holds one team's data, apps and pipelines.
- The **Library** holds the files. The **Data Map** holds the records built
  from them.
- Anything you can click, your AI can do through MCP, as you.

Next: [Lesson 2: Connect your AI](./02-connect-your-ai.md).
