---
hide_table_of_contents: true
title: Orientation and navigation
description: Use the sidebar, Library, Chat, applications, and evidence in a Lodge project.
---

import AnnotatedScreenshot from '@site/src/components/AnnotatedScreenshot';

# Orientation and navigation

Lodge is organized around projects and durable assets. Lodge Free contains one private tenant and one project.

The left sidebar holds **New chat**, the project navigation, and your chats
with the project agent. The project navigation lists, top to bottom,
**Library**, **App store**, **Data Map**, **Connections**, **Branches**,
**Members**, **Apps & API access**, and **Setup**. Each item appears only when your role
allows it. When you can use the project agent, these pages open as tabs beside
your chat, so the agent can see what you are looking at.

The top bar carries the project switcher and the **Project version** control
(Main or the branch you are viewing) on the left and, on the right, search
(Cmd K or Ctrl K), notifications, and the account menu.

Opening a project lands on its Library. The first project you ever open starts
with guided setup instead: connect your AI, say what you want, and watch it get
built in Lodge. **Finish later** leaves it. In a new Lodge Free organization that takes
you to **Start from an app**: the featured apps, ready to install, with links to
the empty project and the setup checklist.

## Fullscreen workspaces

Use **Fullscreen workspace** at the right of the workspace tab bar to hide the project navigation and chat.
Move the pointer to the top edge to reveal the tabs, exit button, and application toolbar. Moving back into the
workspace hides these controls again without resetting the map, editor, or application. Keyboard users can Tab
to **Show workspace controls**, then navigate the revealed controls normally. On a touch screen, tap the top edge.

Press **Escape** or choose **Exit fullscreen** to restore the layout. Close an open menu or dialog first when it
handles Escape. Lodge requests browser fullscreen when supported; if the browser denies it, the workspace still
fills the browser window. The browser controls its own address bar and operating-system menus.

## Library

**Library** lists everything durable in the project: source tables, objects, applications, documents, transforms,
networks, and other workspaces. Use folders and filters to find items by type, people, or modification date. The **New** button creates or uploads assets.
Objects can also be browsed in **Data Map**, where their kinds, relationships, and source mappings are managed.

<AnnotatedScreenshot
  src="/img/project/assets-gallery.png?v=c13a660a683f"
  width={788}
  alt="The Library listing uploaded tutorial files and data tables, with folders, filters, and view controls."
  caption="Library is the durable catalog. Everything the project produces is listed, filterable, and inspectable here."
  callouts={[
    {label: 'Search', x: 57.758, y: 11.875, width: 21.852, height: 5.000},
    {label: 'New', x: 13.093, y: 11.125, width: 8.074, height: 7.000},
  ]}
/>

To upload the tutorial data, click **New** in the Library sidebar, then click
**Upload files**. Add all four CSV files, continue to **Review destinations**, confirm each one shows **Data table**,
and click **Upload 4 files**. Multiple files are accepted in one batch. Lodge preserves each original File and creates
one governed Data Table per CSV. See the controls in the
[guided walkthrough](./guided-walkthrough.md#upload-all-four-tables).

Select an item and choose **View details** to inspect it, or open it to work with it. Workspaces open in tabs
beside your chat. An asset's profile contains its history and evidence.

<AnnotatedScreenshot
  src="/img/getting-started/tutorial-profile-current.png?v=ab63829e99eb"
  alt="The profile of a delivery exception, with its source and relationship count."
  caption="An object profile brings together its identity, source, and evidence."
  callouts={[]}
/>

## Other project pages

- **App store** lists ready-made apps you can install into the project. Search
  them or filter by category, open one to see its screenshots, what it asks you
  to connect and what it adds, then choose **Install** to match it to your own
  record types. The app opens in a chat where the agent fits the rest. It
  appears when your role can create apps. **New > App from template** in the
  Library opens the same store.
- **Data Map** shows the kinds of things your project tracks, how they connect, and where their information comes from; see
  [Data Map](../capabilities/ontology-studio.md).
- **Connections** connects sources and accounts. You sign in to each provider
  here, and Lodge stores the credentials; see
  [Connect your data](./connect-your-data.md).
- **Branches** holds isolated project versions with integrity-checked merges;
  see [Branches and approvals](../capabilities/branches-and-approvals.md).
- **Members** lists project membership and roles. **Add member** gives one
  person a role; **Group access** grants a group defined by your administrator.
- **Apps & API access** registers outside apps, their allowed origins, and who
  can use them.
- **Setup** shows the project goal, its setup checklist, and questions waiting
  for your answer.

Operations waiting for your decision appear under **Needs your OK** in
workspace toolbars and on the project approvals page; see
[Branches and approvals](../capabilities/branches-and-approvals.md).

<AnnotatedScreenshot
  src="/img/project/members.png?v=79fba8e1d54c"
  width={788}
  alt="The Members page listing project members with roles and a group access section."
  caption="Members lists each account's role; Group access grants a whole group at once."
  callouts={[
    {label: 'Add member', x: 88.224, y: 11.625, width: 9.901, height: 3.500},
    {label: 'Grant a group', x: 87.590, y: 41.500, width: 10.535, height: 3.500},
  ]}
/>

## Chat

Chat plans and builds against the active project. Start with the outcome and available data rather than internal Lodge
terminology. Ask the agent to inspect the sources, explain its proposed objects and relationships, and wait for your
approval before it changes the project.

Generated applications inherit Lodge's actual typography, spacing, compact workbench patterns, semantic theme tokens,
active light or dark mode, and tenant branding. They should look like native Lodge panes, not separately themed sites.

## Applications

An application is a governed project asset built on ontology objects and actions. The tutorial builds
**Logistics Control** rather than provisioning it in advance.

![The completed Logistics Control tutorial application.](/img/getting-started/logistics-control-current.png?v=7f1e0249f53e)

The finished application has four compact working regions:

- A status strip for active alerts, critical routes, exposed units, and impacted facilities.
- A native map showing shipment positions and persisted active and alternative road routes.
- A bounded inspector with operational context and valid next actions above the fold.
- A dense alert table for selecting and comparing exceptions.

## Evidence and history

Use asset information and provenance surfaces to answer:

- What source record supplied this fact?
- Which mapping or operation changed the operational object?
- Who or what initiated the change?
- What was the prior state, and how was it reversed?

Lodge leads with a plain-language source chain. Exact locators and technical metadata remain available for audit
without making internal graph terminology the default interface.

### Map and network cards

Drag an entity card by its header to move it. Drag the lower-right handle to
resize it within the map or network pane. Both handles support the arrow keys;
hold Shift for larger steps. Long card content scrolls inside the card.
