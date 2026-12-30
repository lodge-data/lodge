---
hide_table_of_contents: true
title: Build Logistics Control
description: Download source data, upload it, and build a governed logistics application with your AI and Lodge.
---

import AnnotatedScreenshot from '@site/src/components/AnnotatedScreenshot';

# Build Logistics Control

This hands-on tutorial begins with source files, not a finished demo. You will upload four tables, ask Lodge to model
them, review the proposed Data Map, build an app, and try a reversible action. The time required depends on your setup and the build.

After you create your Lodge Free workspace, open your project and follow the steps below.

## Download the data

[Download the Logistics Control tutorial data](/downloads/lodge-logistics-control-tutorial.zip), then unzip it. The
package contains fictional, non-sensitive evaluation data:

| File | Rows | Purpose |
| --- | ---: | --- |
| `suppliers.csv` | 4 | Supplier identity, location, performance, risk, and ownership |
| `facilities.csv` | 3 | Receiving sites, production output, and operations ownership |
| `shipments.csv` | 8 | Inbound shipments, current positions, and persisted OSRM road routes |
| `delivery_exceptions.csv` | 8 | Route alerts, delay, exposure, and prepared recovery plans |

The route columns contain complete persisted OSRM geometry. Lodge must use those values; it must not estimate a route
or draw a straight line between cities.

## Upload all four tables

1. Sign in and open your project. If the guided setup page opens first, select **Finish later**.
2. Click **Library** in the project navigation.
3. Click **New** in the Library sidebar, then select **Upload files**.

<AnnotatedScreenshot
  src="/img/project/assets-gallery.png?v=c13a660a683f"
  alt="The Library showing the New button and tutorial files after upload."
  caption="Use New to upload files. This example shows the Library after the four tutorial files have been uploaded."
  callouts={[
    {label: 'New', x: 13.093, y: 11.125, width: 8.074, height: 7.000},
  ]}
/>

4. Drag `suppliers.csv`, `facilities.csv`, `shipments.csv`, and `delivery_exceptions.csv` into **Choose files**.
   Confirm that the walkthrough lists all four filenames, then continue.
5. In **Review destinations**, confirm all four files show **Data table**. Click **Upload 4 files** and wait until all
   four uploads complete. Lodge keeps each original File and creates one governed Data Table from each CSV.

6. In Library, search each table name and confirm it has a live snapshot and the expected row count above.

Stop if a file failed or a row count differs. Fix the upload before continuing so the app is built from complete data.

## Ask your AI to plan the build

If you use Claude or ChatGPT, connect it to Lodge through MCP using **Setup → Pick your AI**. Follow
[Use your own AI](./use-your-own-ai.md#claudeai-or-chatgpt), then ask your connected assistant to use Lodge and the
current project. Paste the prompt below into that conversation.

<AnnotatedScreenshot
  src="/img/getting-started/setup-project.png?v=d8db63179915"
  alt="The Setup page with Claude.ai or ChatGPT selected under Pick your AI."
  caption="Copy the server address from your own Setup page; the address shown here is from a local example."
  callouts={[]}
/>

Alternatively, use Lodge's built-in agent:

Click **New chat**, paste this prompt, and click the send arrow. Select an available model for your project.

<AnnotatedScreenshot
  src="/img/getting-started/tutorial-new-chat-empty.png?v=784c5cfa8728"
  alt="A Lodge project with the New chat control identified in the left navigation."
  caption="New chat opens an empty conversation in the current project."
  callouts={[
    {label: 'New chat', x: 0.625, y: 7.000, width: 10.750, height: 4.000},
  ]}
/>

<AnnotatedScreenshot
  src="/img/getting-started/tutorial-new-chat-prompt.png?v=0f6ec4c321d3"
  width={680}
  alt="A Lodge chat composer showing the beginning of the tutorial prompt, the model selector, and send control."
  caption="Enter the complete prompt below and review it before sending. The model shown here is an example; choose an available model for your project."
  callouts={[
    {label: 'Prompt', x: 5.882, y: 13.793, width: 85.294, height: 40.000},
    {label: 'Send', x: 92.353, y: 31.724, width: 4.706, height: 22.069},
  ]}
/>

```text
Build a Logistics Control workflow from the four uploaded tables: Suppliers,
Facilities, Shipments, and Delivery exceptions.

First inspect the complete schemas and representative rows. Then plan, but do not
change the project until I approve. The plan must include:

- Supplier, Facility, Shipment, and Delivery exception object types.
- Relationships from each exception to its supplier, receiving facility, and shipment.
- Source-backed latitude/longitude on Shipment and the persisted OSRM route properties.
- Operational states for new, investigating, and resolved exceptions.
- Governed, audited operations to reroute via the prepared El Paso plan, restore the
  disrupted route, resolve the alert, and reopen the exception. The app's one-click
  Replay scenario control should sequence the governed reopen and restore operations.
- A compact React app named Logistics Control with Lodge-native styling: inherit Lodge
  typography, spacing, borders, semantic theme tokens, active light/dark mode, and tenant
  branding. Do not create a custom palette, gradients, decorative cards, or oversized copy.
- The native Lodge geographic map, fitted to the selected route, a dense alert table with
  the total exposed units above it, a bounded inspector, and action controls directly
  below the selected route title so no scrolling is required. Label them Reroute via
  El Paso, Restore disrupted route, Resolve alert, Reopen, and Replay scenario.

Use the uploaded tables as the source of truth. Preserve complete source values and
lineage. Never invent route geometry or put scenario records in shared application code.
```

The agent should respond with a concrete proposal. Before approving it, confirm:

- Each object has a stable source key: `supplier_id`, `facility_id`, `shipment_id`, or `exception_id`.
- Relationships use the source identifiers already present in `delivery_exceptions.csv`.
- Route changes target operational objects through governed actions, not browser state.
- Both active and alternative routes remain persisted and visible.
- Application styling uses Lodge semantic tokens rather than fixed colors.

If the proposal is correct, approve it on the card the agent shows, or reply:

```text
Build this plan now. Verify every mapping and operation, run the application preview,
and stop only when the source tables, ontology, actions, and rendered app agree.
```

Approve requested project writes as the agent creates them. Do not approve a mapping whose source keys, target type,
or relationship target differs from the reviewed plan.

## Check the Data Map

When the build completes, open **Library** and verify the source tables and application:

| Search | Expected result |
| --- | --- |
| `Suppliers` | Source table with 4 rows |
| `Facilities` | Source table with 3 rows |
| `Shipments` | Source table with 8 rows |
| `Delivery exceptions` | Source table with 8 rows |
| `Logistics Control` | React application with a successful preview |

Open **Data Map** to check the kinds and links. In **Design → Blueprint**, check the Supplier, Facility, Shipment, and
Delivery exception kinds and their relationships. In **Explore → Items**, check that the kinds contain 4, 3, 8, and 8
objects respectively. Delivery exceptions are also available under **Explore → Work items**. Individual objects can
also appear in Library, but their kinds, relationships, and mappings are managed in Data Map.

To open a specific object directly, use project-wide **Search** in the top bar, search `EXC-1042`, and select
**EXC-1042 · Battery housing**.

<AnnotatedScreenshot
  src="/img/getting-started/tutorial-search-current.png?v=844bec30cf4e"
  width={672}
  alt="Project search results with the EXC-1042 delivery exception listed first."
  caption="Search for EXC-1042 and open the matching delivery exception."
  callouts={[]}
/>

The result opens the object profile. Review its source, relationships, and evidence there.

<AnnotatedScreenshot
  src="/img/getting-started/tutorial-profile-current.png?v=ab63829e99eb"
  alt="The EXC-1042 object profile showing its source and relationship count."
  caption="The object profile identifies the delivery exception and its source."
  callouts={[]}
/>

Its plain-language source chain should connect the uploaded row to its mapping, object, linked shipment, supplier,
facility, and available actions.

## Test the application

1. In **Library**, open **Logistics Control**.

<AnnotatedScreenshot
  src="/img/getting-started/tutorial-home-current.png?v=bab82d3c9264"
  alt="The project Library listing the Logistics Control application."
  caption="Open the completed application from Library."
  callouts={[]}
/>

2. Select `EXC-1042` in the alert table.
3. Confirm the disrupted carrier route and El Paso alternative are both visible as distinct OSRM road routes.
4. Read the initial values: 72-hour projected delay and 8,400 exposed units.
5. Select **Reroute via El Paso** directly below the route title.
6. Confirm the El Paso geometry becomes active, the disrupted route remains visible as the alternative, and the
   inspector changes to 20 hours drive time, 1,150 miles, 24-hour projected delay, and 2,400 exposed units.

<AnnotatedScreenshot
  src="/img/getting-started/logistics-control-current.png?v=7f1e0249f53e"
  alt="Shipment labels and the planned and alternative OSRM road routes on the delivery alert map."
  caption="The lines follow the saved road routes. Shipment labels identify the loads along the routes."
  callouts={[]}
/>

Map data: [© OpenStreetMap contributors](https://www.openstreetmap.org/copyright), served by [OpenFreeMap](https://openfreemap.org).

<AnnotatedScreenshot
  src="/img/getting-started/logistics-rerouted-current.png?v=7805d81bdeb3"
  alt="EXC-1042 inspector after the El Paso reroute."
  caption="The recovery plan shows 20 hours drive time, 1,150 miles, a 24-hour delay, and 2,400 exposed units."
  callouts={[]}
/>

The aggregate exposure should change from 30,300 to 24,300 units. This is not a color-only status change: the selected
route geometry, route plan, owner, timing, delay, and exposure all change through one governed operation.

Click **Restore disrupted route** to reverse the write. Reroute again, then click **Resolve alert**. Resolution keeps
the recovery road plan but clears its active risk. Click **Replay scenario** to reopen the exception and restore the
disrupted baseline in one step.

## Inspect the operation

Use **Search** to reopen `EXC-1042`, then open activity or history. The operation run should show the actor, previous
values, resulting values, linked Shipment write, and source-backed route evidence. The original uploaded rows remain
unchanged.

## Continue with your own data

Open a new chat and describe the operation you actually want to run: the decision, people, current systems, available
data, action, and measurable outcome. Ask the agent to plan before changing the project. You may keep the tutorial
assets as a reference or archive them before loading your own non-sensitive evaluation data.
