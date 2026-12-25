---
hide_table_of_contents: true
title: SIOP review for manufacturers
description: Upload four planning tables, have Lodge's built-in agent build a governed monthly SIOP review, and check every number before you rely on it.
---

import AnnotatedScreenshot from '@site/src/components/AnnotatedScreenshot';

# SIOP review for manufacturers

Most monthly SIOP meetings start with three numbers that do not agree. Sales has a forecast, finance has a budget,
and the plant has a build plan. Underneath them, safety stock is often still sized for a scare from a year or more
ago, so cash sits in inventory that current demand no longer needs.

In this walkthrough you build the review that settles both questions. You upload four tables for a fictional
manufacturer, ask Lodge's built-in agent to plan and build the model and an app, and then check the result against
numbers given on this page. When you finish you have:

- A Data Map with Plant, Item, Monthly shipment, and Plan line, linked by the identifiers already in the files.
- Safety stock recalculated by Lodge from twelve months of shipments, with the cash tied up in each stale setting.
- A plan table that puts the sales forecast, finance budget, and plant build plan side by side and flags the lines
  that disagree.
- Four governed actions with approval and history: apply a recommended safety stock, restore the previous one,
  approve a consensus quantity, and reopen a plan line.
- An app named **SIOP Review** that your planners, finance partners, and plant schedulers can use in the meeting.

It is written for planning, finance, and operations teams at manufacturers, and for the consultants who run SIOP
for them. Plan on about an hour. Most of it is the agent building while you watch.

## The example company

Northfield Flow Products is a fictional mid-market maker of sump pumps, valves, and pump controls with two plants:
Racine Assembly in Wisconsin and Joliet Machining in Illinois. Its ERP holds safety stock that was set on
2025-06-16, after a supply scare. Demand has settled since then, but nobody has recalculated the settings. The
company is planning January through March 2027.

## Download the data

[Download the SIOP review tutorial data](/downloads/lodge-siop-review-tutorial.zip), then unzip it. The package
contains fictional, non-sensitive evaluation data:

| File | Rows | What it holds |
| --- | ---: | --- |
| `plants.csv` | 2 | Each plant, its manager, master scheduler, and monthly capacity hours |
| `items.csv` | 12 | Each finished good with family, plant, unit cost, lead time, service-level target, the safety stock held today and when it was set, and on-hand inventory as of 2026-11-30 |
| `monthly_shipments.csv` | 144 | Shipped units per item for each month from 2025-12 through 2026-11 |
| `plan_lines.csv` | 36 | The sales forecast, finance budget, and plant build plan for each item for 2027-01 through 2027-03, with an owner for each |

The files are also available one at a time:
[plants.csv](/downloads/siop-review-tutorial/plants.csv),
[items.csv](/downloads/siop-review-tutorial/items.csv),
[monthly_shipments.csv](/downloads/siop-review-tutorial/monthly_shipments.csv), and
[plan_lines.csv](/downloads/siop-review-tutorial/plan_lines.csv).

## Step 1. Upload all four tables

1. Sign in and open your project.
2. Click **Library** in the project navigation.
3. Click **New** in the Library sidebar, then select **Upload files**.
4. Drag all four CSV files into **Choose or drop files**. Confirm the dialog lists `plants.csv`, `items.csv`,
   `monthly_shipments.csv`, and `plan_lines.csv`, then click **Continue**.

<AnnotatedScreenshot
  src="/img/walkthroughs/siop-review/upload-choose.png?v=d34a5640a228"
  alt="The Upload files dialog listing plants.csv, items.csv, monthly_shipments.csv, and plan_lines.csv."
  caption="Add all four files in one upload so the agent sees the complete set."
  callouts={[
    {label: 'Choose or drop files', x: 28, y: 29.5, width: 44, height: 15},
    {label: 'Continue', x: 64.5, y: 81.5, width: 7.5, height: 5},
  ]}
/>

5. In **Review destinations**, confirm all four files show **Data table**, then click **Upload 4 files**.

<AnnotatedScreenshot
  src="/img/walkthroughs/siop-review/upload-review.png?v=392c1aeffdba"
  alt="The Review destinations step showing each of the four CSV files as a Data table, with the Upload 4 files button."
  caption="Lodge keeps each original file and creates one governed data table from it."
  callouts={[
    {label: 'Data table for each file', x: 28, y: 36.5, width: 44, height: 25},
    {label: 'Upload 4 files', x: 63, y: 81.5, width: 8.5, height: 5},
  ]}
/>

6. Wait for **Upload complete**. Library shows each original file and its data table. Check the row counts against
   the table above: 2, 12, 144, and 36.

<AnnotatedScreenshot
  src="/img/walkthroughs/siop-review/upload-complete.png?v=561117d88897"
  alt="Library after upload, listing each CSV file next to its data table with row counts of 12, 144, 36, and 2."
  caption="Each data table shows its row count. Stop and fix the upload if a count differs."
  callouts={[
    {label: 'Row counts', x: 86.5, y: 27, width: 8, height: 42},
  ]}
/>

## Step 2. Start a chat and choose the model

1. Click **New chat** in the project navigation.
2. Open the model menu under the chat box and choose your model. This walkthrough was verified with
   **GPT-6.1 Terra (Azure)**. Another strong model your workspace offers can work, and the checks in Step 6 tell you
   whether it did.

## Step 3. Paste the build prompt

Paste this prompt into the chat box as written and click the send arrow.

```text
Build a monthly SIOP review for Northfield Flow Products from the four uploaded tables: plants, items, monthly_shipments, and plan_lines.

First inspect the complete schemas and every row. Then plan, but do not change the project until I approve. The plan must include:

- Plant, Item, Monthly shipment, and Plan line object types, keyed by plant_id, item_id, shipment_record_id, and plan_line_id.
- Relationships: each Item is made at its Plant, each Monthly shipment is for its Item, and each Plan line is for its Item.
- Safety stock math computed by Lodge from the Monthly shipment rows, not typed in by hand. For each Item:
  - lead time in months = lead_time_weeks * 12 / 52
  - z = 1.645 when service_level_target is 0.95 and 2.054 when it is 0.98
  - recommended safety stock = round up (z * sample standard deviation of the 12 months of shipped_units * square root of lead time in months)
  - trapped cash = max(current safety_stock_units - recommended, 0) * unit_cost_usd
  - shortfall = max(recommended - current safety_stock_units, 0)
- A Plan line is out of agreement when (largest - smallest of sales_forecast_units, finance_budget_units, plant_build_plan_units) / sales_forecast_units is more than 10%.
- Governed, audited actions:
  - Apply recommended safety stock (on an Item): sets safety_stock_units to the recommended value, sets safety_stock_set_on to today, and keeps the previous value so it can be restored.
  - Restore previous safety stock (on an Item).
  - Approve consensus quantity (on a Plan line): takes the agreed units and a short reason, and marks the line approved.
  - Reopen plan line (on a Plan line).
- A compact React app named SIOP Review with Lodge-native styling (Lodge typography, spacing, borders, semantic theme tokens, light and dark mode; no custom palette, gradients, or decorative cards). It shows:
  - a summary line with total trapped cash, items under-protected, and plan lines out of agreement;
  - a safety stock table: item, family, plant, current, recommended, trapped cash, shortfall, days of supply, set on;
  - a plan table grouped by family and month that puts sales forecast, finance budget, and plant build plan side by side and flags lines out of agreement;
  - a bounded inspector for the selected item or plan line with its action buttons directly under its title.

Use the uploaded tables as the source of truth. Keep complete source values and lineage. Do not put scenario numbers or records in application code.
```

<AnnotatedScreenshot
  src="/img/walkthroughs/siop-review/prompt-terra.jpg?v=8882083de4dc"
  width={720}
  alt="The chat box holding the end of the SIOP build prompt, with GPT-6.1 Terra (Azure) chosen in the model menu below it."
  caption="Check the model under the chat box before you send."
  callouts={[
    {label: 'Prompt', x: 31.5, y: 53, width: 40.5, height: 24.5},
    {label: 'Model', x: 32, y: 77, width: 13, height: 4.5},
    {label: 'Send', x: 71.5, y: 71, width: 3, height: 6.5},
  ]}
/>

## Step 4. Read the plan before you approve it

The agent first reads all 194 rows, then replies with a plan and waits. It should not change the project yet.
Before you approve, confirm the plan contains each of these:

- **Inspection.** It reports 2 plants, 12 items, 144 monthly shipments, and 36 plan lines.
- **Keys.** Each type uses its source key: `plant_id`, `item_id`, `shipment_record_id`, and `plan_line_id`.
- **Links.** Item to Plant through `plant_id`, and Monthly shipment and Plan line to Item through `item_id`.
- **Math in Lodge.** Recommended safety stock, trapped cash, shortfall, and plan agreement are computed from the
  records, with the formulas from the prompt. No figure is typed into the app.
- **Days of supply.** The agent proposes a definition. The checked numbers below use on-hand units divided by average
  daily shipments over the twelve months, where average daily shipments are the monthly average times 12, divided
  by 365.
- **Restore keeps history.** Apply records the previous value and its set date, and Restore puts both back.
- **Refresh conflicts.** A later refresh of `items.csv` must not silently overwrite a safety stock you approved. The
  plan should keep the source value and the approved value apart and show you any conflict.
- **The app.** SIOP Review with the summary line, both tables, and an inspector whose buttons sit under its title.

If something is missing or different, reply with what to change and ask for a revised plan. Approve only when the plan
matches.

<AnnotatedScreenshot
  src="/img/walkthroughs/siop-review/plan-approve.jpg?v=7efa12753ab9"
  width={720}
  alt="The end of the agent's plan, covering the SIOP Review app and verification, followed by its request for approval of the days-of-supply definition, restore behavior, and refresh-conflict handling."
  caption="The plan ends by asking you to approve the decisions it made on your behalf."
  callouts={[
    {label: 'Approval request', x: 25, y: 72, width: 52.5, height: 8.5},
  ]}
/>

## Step 5. Approve the build

Send this reply. If your plan raised different open questions, name the ones you accept instead.

```text
Approved, including your days-of-supply definition, restoring the previous set date, and the refresh-conflict handling. Build this plan now. Verify every mapping, computed value, and action, run the SIOP Review app preview, and stop only when the source tables, the Data Map, the actions, and the rendered app agree.
```

The agent now creates the types, maps all 194 rows, links them, adds the four actions, builds the app, and checks its
own work. It checks the app by running it in your browser, so keep **SIOP Review** open beside the chat while it
works. If the app is not open, the agent stops and asks you to open it. Click **+** in the workspace tabs, choose
**SIOP Review** under **Open**, and keep the chat panel showing.

The agent may also ask you to approve test runs of the actions under **Needs your OK**. It runs them on a separate
test branch, so Main does not change. You can approve them, or skip them and try the actions yourself in Step 7.

The build takes a while. To stop it, click **Stop**. The agent pauses and picks up again when you send it a message.

## Step 6. Check the numbers

Open **SIOP Review**. The summary line must read **$581,428.50 trapped cash**, **1 item under-protected**, and
**12 plan lines out of agreement**.

<AnnotatedScreenshot
  src="/img/walkthroughs/siop-review/app-item-selected.jpg?v=60470032b9f1"
  width={720}
  alt="The SIOP Review app showing the summary line, the safety stock table with NF-P100 selected, and the inspector with its Apply recommended safety stock button."
  caption="Select a row to load it in the inspector. Its actions sit directly under its title."
  callouts={[
    {label: 'Summary line', x: 4.5, y: 30.5, width: 40, height: 5.5},
    {label: 'NF-P100 selected', x: 1.5, y: 88, width: 70, height: 7},
    {label: 'Apply recommended safety stock', x: 80.5, y: 44.5, width: 13.5, height: 6},
  ]}
/>

Every row of the safety stock table must match this table. Days of supply may differ in the last decimal if your
agent rounds differently.

| Item | Description | Current | Recommended | Trapped cash | Shortfall | Days of supply |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| `NF-P100` | Sump pump, 1/3 HP | 1,900 | 385 | $103,020.00 | 0 | 37.5 |
| `NF-P150` | Sump pump, 1/2 HP | 1,500 | 374 | $94,584.00 | 0 | 40.3 |
| `NF-P300` | Utility transfer pump | 700 | 284 | $46,592.00 | 0 | 46.8 |
| `NF-P420` | Sewage ejector pump | 480 | 224 | $67,840.00 | 0 | 56.9 |
| `NF-V210` | Ball valve, 1 in. brass | 4,200 | 829 | $48,879.50 | 0 | 40.2 |
| `NF-V215` | Ball valve, 2 in. brass | 2,300 | 342 | $60,698.00 | 0 | 41.1 |
| `NF-V340` | Check valve, 2 in. | 950 | 197 | $31,626.00 | 0 | 50.3 |
| `NF-V480` | Backflow preventer, 3/4 in. | 260 | 125 | $24,030.00 | 0 | 77.4 |
| `NF-C050` | Float switch | 2,600 | 487 | $46,486.00 | 0 | 36.9 |
| `NF-C120` | Duplex pump controller | 190 | 108 | $25,420.00 | 0 | 70.8 |
| `NF-C200` | High-water alarm | 1,100 | 273 | $32,253.00 | 0 | 42.4 |
| `NF-C310` | Battery backup unit | 260 | 564 | $0.00 | 304 | 30.5 |

Eleven items hold more safety stock than current demand needs. One, the `NF-C310` battery backup unit, holds less: its
demand grew since the settings were made, so it is short 304 units even while the rest of the portfolio carries
$581,428.50 of excess. That pairing is the usual finding in a first review.

Scroll to **Plan alignment**. It lists each plan line by family and month with the three numbers side by side. Twelve
lines are out of agreement: `NF-C120`, `NF-C310`, `NF-P100`, and `NF-V480` in each of 2027-01, 2027-02, and 2027-03.
For example, `PL-2027-01-NF-P100` has a sales forecast of 2,549, a finance budget of 2,746, and a plant build plan of
2,402. The spread of 344 units is 13.5% of the forecast.

<AnnotatedScreenshot
  src="/img/walkthroughs/siop-review/plan-alignment.jpg?v=be3ba6161da1"
  width={720}
  alt="The Plan alignment table listing plan lines by family and month with sales forecast, finance budget, plant build plan, agreement, and review status."
  caption="Lines whose spread is more than 10% of the sales forecast read Out of agreement."
  callouts={[
    {label: 'Plan alignment', x: 4.5, y: 38, width: 12, height: 5},
    {label: 'Out of agreement', x: 57.5, y: 54.5, width: 11.5, height: 6},
  ]}
/>

The family totals for each month, as sales forecast / finance budget / plant build plan, are:

| Family | 2027-01 | 2027-02 | 2027-03 |
| --- | --- | --- | --- |
| Controls | 5,124 / 5,315 / 5,026 | 5,017 / 5,201 / 4,918 | 5,051 / 5,237 / 4,953 |
| Pumps | 5,405 / 5,765 / 5,209 | 5,316 / 5,670 / 5,127 | 5,353 / 5,707 / 5,160 |
| Valves | 8,861 / 9,178 / 8,817 | 9,165 / 9,491 / 9,118 | 8,779 / 9,092 / 8,734 |

If any value differs, tell the agent which one and what this page expects, and ask it to find the cause in the data
before it changes anything.

## Step 7. Try the governed actions

Every action asks for approval before it writes, and every write is recorded. Try all four, and return each record to
its source values when you finish.

### Apply and restore a safety stock

1. In the safety stock table, select `NF-P100`.
2. Click **Apply recommended safety stock** in the inspector. The approval shows the exact change: 1,900 units set on
   2025-06-16 becomes 385 units set today, and the previous value and date are kept.

<AnnotatedScreenshot
  src="/img/walkthroughs/siop-review/apply-approval.jpg?v=357689adaa6d"
  width={720}
  alt="The Approvals dialog for Apply recommended safety stock on NF-P100, showing the previous units 1900, the previous set-on date 2025-06-16, and recommended units 385."
  caption="The approval names the record and every value the action will write."
  callouts={[
    {label: 'Approve & run', x: 61, y: 82, width: 7.5, height: 6.5},
  ]}
/>

3. Click **Approve & run**, confirm, close the dialog, and click **Refresh** in the app. `NF-P100` now reads 385,
   its trapped cash is $0.00, and the summary drops by $103,020.00 to **$478,408.50**.

<AnnotatedScreenshot
  src="/img/walkthroughs/siop-review/app-after-apply.jpg?v=76aaf0908385"
  width={720}
  alt="The SIOP Review app after the change, with the summary at $478,408.50 trapped cash and NF-P100 at 385 units set on 2026-12-09."
  caption="After the approved change, the summary and the row update together."
  callouts={[
    {label: 'New total', x: 4.5, y: 30.5, width: 40, height: 5.5},
    {label: 'Restore previous safety stock', x: 80.5, y: 50, width: 13.5, height: 6},
    {label: 'NF-P100 at 385', x: 1.5, y: 88, width: 70, height: 7},
  ]}
/>

4. Click **Restore previous safety stock**, approve it, and refresh. `NF-P100` is back to 1,900 set on 2025-06-16,
   and the summary is back to $581,428.50.

### Approve and reopen a plan line

1. In **Plan alignment**, select `PL-2027-01-NF-P100`.
2. In the inspector, enter **Agreed units** of 2549 and a short reason, such as
   `Build to the sales forecast. The promotion in the budget was cancelled.`
3. Click **Approve consensus quantity**. The approval shows the agreed units and the reason. Approve and run it.

<AnnotatedScreenshot
  src="/img/walkthroughs/siop-review/consensus-approval.jpg?v=e6736a2a3f67"
  width={720}
  alt="The Approvals dialog for Approve consensus quantity on PL-2027-01-NF-P100, showing the reason and agreed units 2549."
  caption="The consensus quantity and its reason are recorded with the plan line."
  callouts={[
    {label: 'Reason', x: 26, y: 56.5, width: 47, height: 7.5},
    {label: 'Approve & run', x: 61, y: 72, width: 7.5, height: 6.5},
  ]}
/>

4. Refresh the app. The line's review status reads **approved**. Its sales forecast, finance budget, and build plan
   are unchanged, because the source numbers belong to their owners.

<AnnotatedScreenshot
  src="/img/walkthroughs/siop-review/plan-approved.jpg?v=52a0236306d7"
  width={720}
  alt="The plan table with PL-2027-01-NF-P100 showing 2,549, 2,746, and 2,402, Out of agreement, and review status approved."
  caption="Approval changes the review status, never the source forecast, budget, or build plan."
  callouts={[
    {label: 'Approved line', x: 4, y: 89.5, width: 73, height: 6},
  ]}
/>

5. Select the line again and click **Reopen plan line**, then approve it. The status returns to **open**.

## Step 8. Inspect the Data Map and the history

Open **Data Map**. In **Design**, the overview must read **No problems**, with 4 real-world kinds and 3 link kinds.

<AnnotatedScreenshot
  src="/img/walkthroughs/siop-review/data-map-overview.jpg?v=716105af110b"
  width={720}
  alt="The Data Map Design overview showing 194 links built, No problems, and Kinds and links with 4 real-world kinds and 3 link kinds."
  caption="The overview confirms the model is complete and consistent."
  callouts={[
    {label: 'No problems', x: 90.5, y: 13.5, width: 8, height: 5.5},
    {label: 'Kinds and links', x: 11.5, y: 57.5, width: 20, height: 14},
  ]}
/>

Open **Blueprint**, then **Links**. You should see the three relationships from the plan: an Item is made at a Plant,
a Plan line is for an Item, and a Monthly shipment is for an Item, each many to one.

<AnnotatedScreenshot
  src="/img/walkthroughs/siop-review/data-map-links.jpg?v=bc4087008a84"
  width={720}
  alt="The Blueprint Links view listing made at from item to plant, for item from plan line to item, and for item from monthly shipment to item, each many to one."
  caption="Each link uses an identifier that was already in the source files."
  callouts={[
    {label: 'Three links', x: 14, y: 28, width: 84, height: 22},
  ]}
/>

Open **Operate**. The four actions are listed with the kind of record each one changes.

<AnnotatedScreenshot
  src="/img/walkthroughs/siop-review/data-map-actions.jpg?v=b672e620e866"
  width={720}
  alt="The Operate Actions list showing Apply recommended safety stock, Approve consensus quantity, Reopen plan line, and Restore previous safety stock."
  caption="Actions are part of the Data Map, so the app and the agent use the same governed operations."
  callouts={[
    {label: 'Four actions', x: 10.5, y: 30, width: 88, height: 31},
  ]}
/>

Finally, open the `NF-P100` record from **Explore**. The source values still come from `items.csv`: 1,900 units set
on 2025-06-16. The values your actions wrote sit beside them, each with its history and the action that produced it.
Expand **Safety stock override active** to see that Restore set it back to false, and that the earlier value from
Apply is kept as history.

<AnnotatedScreenshot
  src="/img/walkthroughs/siop-review/record-history.jpg?v=53e6a9b416ed"
  width={720}
  alt="The NF-P100 record listing source properties cited to items.csv and action-written properties with history, with Safety stock override active expanded to show it was computed by Restore previous safety stock."
  caption="Source values and approved changes stay apart, and each change cites the action that made it."
  callouts={[
    {label: 'Source: items.csv', x: 90, y: 16.5, width: 5.5, height: 22},
    {label: 'Change history', x: 14, y: 51, width: 84, height: 34},
  ]}
/>

## Continue with your own data

The same prompt works for your own plans once you change the names. Export the four tables from your ERP and planning
tools with the same columns, or tell the agent which of your columns hold each value. Keep the instruction to plan
first, read the plan against Step 4, and build your own check table from a few items you already know well before you
rely on the full review.

When a new month arrives, ask the agent to add the new shipments and plan lines to the same data tables and refresh the
mappings. Because the plan keeps source values and approved values apart, a refresh updates the source values without
overwriting a safety stock or consensus quantity you approved, and the record shows both.
