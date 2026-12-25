---
title: "Lesson 3: Bring data in"
description: Upload files into a Lodge project as data tables and documents, tag them, watch the runs that bring them in, and see every saved version, in Lodge and from your AI.
---

import Screenshot from '@site/src/components/Screenshot';
import VideoEmbed from '@site/src/components/VideoEmbed';

# Lesson 3: Bring data in

<VideoEmbed src="10Kq0aJHfm8" title="Lesson 3: Bring data in" caption="Watch the lesson, or read it step by step below." />

Maya has a spreadsheet of carrier rates that is not in Lodge yet. She uploads
it. Lodge keeps the original file and turns it into a **data table** the rest
of the project can use.

Uploading is one way in. **Connections** pulls from systems such as cloud
drives, databases and business apps on a schedule. See
[Connect your data](../getting-started/connect-your-data.md). Either way, the
data lands as tables in the Library.

## In Lodge

### Upload a file

Open **Library**, select **New**, then **Upload files**. Drop files on the
dialog or select **Choose or drop files**.

<Screenshot id="upload-choose" caption="Start an upload from Library, New, Upload files." />

Select **Continue**. Lodge shows what it recognized each file as and where it
will go. A CSV or a worksheet becomes a **Data table**. Change the folder with
**Change** if you want it somewhere other than the folder you started from.

<Screenshot id="upload-review" caption="carrier-rates.csv becomes a data table in Shared files. Lodge keeps the original file too." />

Select **Upload 1 file**.

### Check what you got

Open the table. Its page shows the columns, the row count and a preview. Every
time the table changes, Lodge saves a new version. **Versions** lists each one
with its row count, and **Preview this version** opens the rows exactly as they
were then.

<Screenshot id="table-info" caption="The Delivery exceptions table's versions. Any earlier version can be previewed." />

Versions matter later. When Lesson 6 traces a value back to its source, the
trail ends at a row in a specific version of a table, so you can see the value
as it was when Lodge read it.

### Upload a document

Documents come in the same way. Maya also has her signed agreement with
Ridgeline Freight, `ridgeline-freight-agreement.pdf`. She selects **New**, then
**Upload files**, picks the PDF and selects **Continue**. Lodge recognizes a PDF
as a **Searchable document** and keeps the original file too.

<Screenshot id="upload-document-review" caption="ridgeline-freight-agreement.pdf becomes a searchable document. Lodge keeps the original file too." />

Select **Upload 1 file**. Lodge opens the original file. Its **Convert** section
names the document Lodge made from it. In the Library the agreement is now
listed twice: the original file, and the document.

### Tag it

Tags help people find things later. Point at the document's row in the Library
and select **Tags and note** (the tag icon). Select **Tag** and type a name.
Choose a color from the swatch and press Enter, or press Enter to keep the
default. Selecting a suggested tag reuses its saved color. Maya adds two tags,
**contract** and **Ridgeline Freight**. Remove a tag with the **x** on its chip. The same dialog holds the item's note.

<Screenshot id="document-tags" caption="The Tags and note dialog with the document's two tags." />

Close the dialog. The tags show in the document's row, in its **Details** panel
and in the Data Map.

To see what carries a tag, open **More Library options** (the three dots at the
top right) and select **All assets and filters**. This view lists every item in
the project, whatever folder it is in. Select the grouping button, which reads
**None**, and choose **Tag**. Each tag gets its own group, and items with no
tags are grouped last under **Untagged**.

<Screenshot id="library-by-tag" caption="All assets and filters, grouped by Tag. The contract group holds the Ridgeline Freight agreement." />

### Watch the runs

The activity button at the top right of the Library opens **Running tasks**.
When some tasks need attention, the button reads that and shows a red count.
**Running tasks** has three tabs:

- **Run health**: tasks that need attention come first, each with its status
  and the reason. **Show all** lists the sources a task covers, and **Dismiss**
  hides a task until it fails again. Below are the project's pipelines and
  connections, then **Recent runs**, newest first. An upload shows here as
  **File promotion**. Filter the list by status with the menu beside
  **Recent runs**.
- **Copies and downloads**: copies and downloads started from the Library.
- **Storage cleanup**: cleanups of stored table files.

<Screenshot id="running-tasks" caption="Run health: a blocked Data Map processing task needs attention, then the project's pipelines, connections and recent runs." />

In this project, **Data Map processing** is blocked for three tables with the
reason **Ontology contract incomplete**. That is what a task that needs
attention looks like: its status, how many sources it covers, and why.

Each item also keeps its own history. Select the document in the Library, then
**View details** and **Full details**. On its page, open **Asset tools** and
select **Activity** to see what happened to it, who did it and when.

<Screenshot id="document-activity" caption="The agreement's Activity: Maya tagged it contract and Ridgeline Freight." />

## From your AI

> Upload carrier-rates.csv to Supply operations as a table, then show me the
> first five rows.

Your AI calls `upload_table` with the file. Uploading starts a background job,
so it follows the job with `get_ingestion_job` until the table is ready, then
calls `preview_table`. It answers with the table's name, row count and the
first rows. If the same file is already in the project, Lodge says so and
points to the existing table instead of making a copy.

> How many rows and columns does the Delivery exceptions table have?

It calls `list_tables` to find the table and `get_table` with its counts.

> Upload mesa-air-cargo-agreement.pdf to Shared files, and tag it contract and
> Mesa Air Cargo.

Your AI calls `upload_document` with the file. Lodge keeps the PDF as a document
and answers with its id. Then it calls `create_tag` once for each tag, with the
document's id.

> Which documents in Supply operations are tagged contract?

It calls `get_project_workspace` with `kind` set to `document` and `tag` set to
`contract`, and answers with each document and its tags: here, both carrier
agreements.

Your AI cannot see passwords for a connection. When a source needs a sign-in,
it asks you to connect it in **Connections**, where you enter credentials in
Lodge's own form.

## What you learned

- Files and connected systems both become **tables** in the Library.
- Lodge keeps the original file and every version of every table.
- Documents come in the same way. Tags help people find them, and **All
  assets and filters** groups the Library by tag.
- **Running tasks** shows every run and what needs attention. Each item keeps
  its own **Activity**.
- Your AI can upload tables and documents, tag them and read them, and leaves
  sign-ins to you.

Next: [Lesson 4: Model it, the Data Map](./04-model-it-the-data-map.md).
