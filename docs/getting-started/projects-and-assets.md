---
title: Projects and assets
description: Organize work, load complete data, and understand asset identity and materializations.
---

import VideoEmbed from '@site/src/components/VideoEmbed';

# Projects and assets

Projects keep data, permissions, ontology definitions, applications, and operations inside one governed context. Lodge
Free provides one empty project named **First project**.

## Asset identity and content

An asset has a stable Lodge ID and metadata. Its content may be represented by versioned snapshots or revisions. For
example, a DataTable remains the same asset while each ingest or transform creates a new transaction and advances the
live snapshot. An App Workspace remains the same asset while source revisions change.

This distinction makes it possible to point lineage at the exact materialization used by a result without losing the
human-facing identity of the table or application.

## Add a table

1. Open **Library**, click **New**, and select **Upload files**.
2. Select one or more CSV, TSV, or supported Excel files, then continue to **Review destinations**.
3. Confirm each file is routed to **Data table**. A workbook creates one Data Table per worksheet.
4. Complete the upload and wait for a live snapshot.
5. Open each table and verify row count, columns, and complete values.
6. Create or approve an ontology mapping only after the source table is correct.

The same upload action accepts documents, videos, and arbitrary files. Lodge preserves the original File as the byte
authority, creates a governed Document, Data Table, or Video when it recognizes the format, and keeps unsupported
formats as Files. A failed conversion never discards the uploaded File.

Video Workspace markers can link to ontology records in the same project and branch. Select a marker and choose
**Open linked record** to inspect it. Record permissions still apply when following the link. Integrations attach
the optional `entity_id` when saving a marker; saving or editing a marker preserves that reference.

Lodge preserves complete source values. UI previews may be bounded for usability, but the durable value is not silently
truncated.

## Connect a source

Connectors create or update project assets from an external source. Configuration, secrets, sync state, and resulting
assets are separate concerns: operators can rotate credentials or diagnose a failed sync without rewriting the
downstream ontology.

See [Data integration](../capabilities/data-integration.md) for ingestion patterns.

## Find an asset

Use the search icon in the header or press **Cmd K** on Mac (**Ctrl K** on Windows/Linux).
Inside a project, search stays in that project. If indexed search is unavailable or returns no matches,
the palette uses Library's asset-name search so unindexed assets can still be found. **See all results**
opens the project's Library with the same query. Outside a project, the palette uses cross-project indexed search.
To search every project you can open, type your search and select **Search all projects** under the results.
Outside a project, **See all results** opens the same page. The search page has **Kind** and **Project** filters on
the left.

<VideoEmbed src="Q3TdZ6QjbRM" title="How to search across Lodge" caption="A short how-to video. The steps are written out here too." />

## Asset status

Assets expose operational states such as pending, processing, ready, failed, and archived where applicable. A failed
asset remains visible with an operator-readable error; Lodge does not represent incomplete processing as success.

Archiving removes an asset from normal active lists but preserves governed history. Deleting or purging is a separate,
more destructive operation and may be restricted by policy or downstream dependencies.

## Permissions

Project membership determines the capabilities a user receives. Read, write, export, publish, application, ontology,
and administrative operations are checked at API boundaries. A URL or asset ID is not authority by itself.

Lodge Free has one administrator, so collaboration controls are visible but additional membership is blocked by plan
policy.
