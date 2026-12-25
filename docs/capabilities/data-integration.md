---
hide_table_of_contents: true
title: Data integration
description: Ingest complete source data, create governed tables, and build repeatable data pipelines.
---

import AnnotatedScreenshot from '@site/src/components/AnnotatedScreenshot';

# Data integration

Data integration moves files, records, documents, and external-system data into durable project assets. Lodge keeps
the complete ingested value first, then creates searchable, tabular, or derived representations with explicit status
and lineage.

## Integration paths

| Path | Choose it when | Result |
| --- | --- | --- |
| File upload | You have a bounded CSV, spreadsheet, document, or media file | A project asset and processed representation |
| External source | A source must sync repeatedly | A pipeline that pulls the source on a schedule, with durable assets and run history |
| SQL or Python transform | Existing tables need deterministic reshaping | Versioned output table and transform run |
| API | Another system pushes controlled records or triggers | Scoped API request with audit context |

For what each connector reads and writes, and how it signs in, see the public [integration directory](https://lodgelabs.ai/integrations/).

## Structured tables

Lodge detects columns and types, preserves a stable internal row identity, writes a versioned snapshot, and advances
the table's live transaction. The table records row count, schema, source path, content hash, and materialization
context. Re-import behavior is explicit: duplicate content can be deduplicated, while connector and transform updates
advance the intended asset.

Before using a table downstream, verify column names, inferred types, primary-key candidates, null behavior, and row
count. A clean table contract is cheaper than correcting object identities after materialization.

### Update an uploaded table

An upload normally creates a new table. Two options on `POST /api/tables/upload` write to an existing uploaded table
instead. Both need the same `asset.write.content` permission as any upload, and both run inside the checked-out
project branch, so a branch gets its own working copy and Main is unchanged until the branch merges.

| Form field | Effect |
| --- | --- |
| `append_to_table_id` | Adds the file's rows to the table. Use it to load an extract larger than one upload in parts. |
| `replace_table_id` | Replaces every row of the table with the file's rows. |

If a first chunk has only blank values in a column, a later upload can correct
its inferred type to text after checking the complete table. That correction
requires access to all rows and columns, preserves explicit type overrides,
and is recorded in schema history. Conflicting non-blank types are rejected.
For older tables, mapping profiles also report sampled text that disagrees with
the registered type; a compaction by a fully authorized user repairs the schema.

A replacement keeps the table's id, name, and physical table name, and records the new rows as a new version of the
table. Mappings, lineage, and version history see a new revision of the same table, so a mapping built on it can be
re-materialized without being rebuilt.

The table's source then names the replacing file. A table converted from a Library file stops being listed as made
from that file, and its source trail no longer leads back to it, because the file no longer holds the table's current
rows. The file's rows stay readable as the table's earlier version. On a project branch this happens when the branch
merges, since Main keeps the file's rows until then. Converting the Library file again makes a new table from its rows.

The file must have exactly the table's columns, in any order. This is the same rule appends follow. A file with a
missing or extra column fails the upload job and the table keeps its current rows. To change a table's columns, upload
the file as a new table and point the mapping at it.

Only tables created by a table upload can be replaced. Lodge records which surface created each table when it creates
it, so a file name never decides this. A table synced by a connector, or written by a transform, a pipeline, a stream or
a model run, is refused with a conflict error, because its next sync or run would overwrite the uploaded rows. Update
those tables through the surface that produces them instead.

A table opened as a spreadsheet can still be replaced. The spreadsheet remembers which version of the table it was
loaded from. After a replacement, committing the spreadsheet back to the table is refused with a conflict error until
you sync the spreadsheet from the table, so an older copy of the rows never overwrites the new file. A table with a
restricted audience can be replaced only by someone in that audience.

A pipeline function that names an existing table as one of its outputs does not gain the right to write to it. A
pipeline only ever replaces tables it created itself from its own rows.

Every table gets its own physical table name, even when two tables share a display name. A transform named like an
existing table writes to a separate table and never touches the existing one.

<AnnotatedScreenshot
  src="/img/data-integration/data-table-asset.png?v=8827af2ff361"
  width={690}
  alt="A closeup of the Suppliers Data Table showing its detected schema, source file, storage health, and rows."
  caption="The source table keeps its detected schema and rows together. Its lineage view traces the assets derived from it."
  callouts={[
    {label: "Detected schema", x: 1.449, y: 24.746, width: 96.811, height: 38.644},
  ]}
/>

## External sources

External sources (APIs, cloud drives, feeds, databases) are added inside a
pipeline: pick the source, provide credentials, and schedule the
pull. Each sync run records what it fetched and which assets it created or
advanced, so an operator can rotate credentials or diagnose a failed sync
without rewriting the downstream ontology.

A synced file keeps one Library entry for its source identity within the
connector and project branch. Changed content creates a revision with its own
stored bytes; unchanged content reuses the current file. On the next sync,
older duplicate entries from the same source are archived. Their original
links, stored bytes, and lineage remain available. Each archived copy keeps
its own history and access restrictions; the surviving file's source chain
links to those earlier copies.
Archiving the surviving file keeps it hidden while later syncs update it.

## Documents and unstructured data

Documents retain the original content and processing state. Searchable chunks, extracted metadata, summaries, and
embeddings are derived representations. A failed extraction remains visible; it is not silently treated as an empty
document.

### Page-cited extraction

Entity and relationship extraction cites every fact back to where it was read. Each extracted mention and relation
carries a document locator naming the chunk (`chunk_id` and `chunk_index`), the page (`page_number`), and the
character span of the quoted passage inside that chunk (`start_offset` and `end_offset`). The locator is stored on the
entity or relationship contribution and on the lineage edge from the document to the entity, so a profile or
provenance view can open the exact page. When a chunk spans several pages, the page is the one whose parsed text
contains the passage. Evidence that cannot be found in the document gets no locator rather than a guessed one.

A document's ontology contract can list allowed entity and relationship types. Extraction still reads the whole
document, but only records and relations that resolve to an allowed type are written to the graph. The rest are kept
as raw observations (`entity_type_out_of_scope` and `relation_relationship_type_out_of_scope`) with their evidence and
locator, so a reviewer can widen the contract instead of re-extracting. An empty list, or `*`, allows every type.

A source whose contract is incomplete, such as a synced table with no ontology mapping, shows one **blocked** run in
the Data Map's run list. Later refreshes that hit the same block update that run's refresh count and last-blocked time
instead of adding another run. Configuring the source, or any other outcome, starts a new run.

### Page text and quote checks

`GET /api/documents/{document_id}/pages/{page_number}` returns one page's text: the page's parsed elements in order,
separated by a blank line, with each element's id, type and offsets in that text. Pages larger than 500,000 characters
are refused with a pointer to the full element listing rather than cut short.

`POST /api/documents/{document_id}/verify-quote` checks that a quote appears on a cited page or chunk. Send `quote` and
exactly one of `page_number`, `chunk_index` or `chunk_id`. The response status is `verified` (with offsets and the
element the quote sits in), `mismatch` (with `found_on_pages` listing any pages where the quote does occur),
`page_not_found` or `chunk_not_found`. The search for other pages reads at most two million characters of page text; when it stops early the response sets `search_truncated` to true, so an empty `found_on_pages` is not mistaken for proof the quote is absent. Matching is verbatim after normalisation: runs of whitespace become one space,
curly quote marks become straight ones, dash styles become a hyphen, ligatures and other compatibility characters are
folded, soft hyphens are dropped, and a word hyphenated across a line break is joined (a compound word keeps its
hyphen). Case, numbers, punctuation and word order must match.

Both routes require the `asset.read.content` capability on the document's project, follow consent and export-control
policy, answer 404 for deleted documents, and record disclosure on protected projects. Pass `project_id` to refuse a document from any other project. The TypeScript SDK
exposes them as `getDocumentPage` and `verifyDocumentQuote`, and `uploadDocument` ingests a document into the project. A document uploaded from an App Workspace app is always processed
in the background.

### Property values from a document

`POST /api/ontology/entities/{entity_id}/properties/{property_name}/document-evidence` writes a property value together
with the document passage that states it. Send `value`, `document_id` (a document in the entity's project),
`page_number` and the exact `quote`, plus `chunk_id` when known and `corrects` when the value fixes a mistake. The quote is verified on the cited
page in the same transaction as the write, with the matching rules above. A quote that is not on the page is refused
with 422, the response carries the verification result (including `found_on_pages`), and nothing is written.

The write goes through the same governed path as a profile edit: the `ontology.data.write` capability, property and
type checks, the rule that a value which changed over time is written dated, and branch scope. The caller must also be
able to read the document's content, and an API key needs both the `write:entities` and `read:documents` scopes. A document or entity outside the caller's reach, or a document whose consent was
revoked, answers 404.

A verified write records the property's provenance with source kind `document`, the page, the chunk, the passage
offsets, the quote and the stored verification result, and a `quotes_from` citation from the document to the entity.
`GET /api/ontology/entities/{entity_id}/properties/{property_name}/provenance` returns a `citation` object on each such record, and
`GET /api/assets/entity/{entity_id}/citations` returns the quote with each document citation. A reader who may not read
the document's content, or an API key without `read:documents`, gets `quote: null` and `quote_withheld: true` instead of the passage, and on the provenance read
no document title. The MCP tool is
`assert_entity_property_from_document`, and the TypeScript SDK exposes it as `assertPropertyFromDocument`.

## Transforms

SQL and Python transforms are project assets with versioned inputs and outputs. Runs record status, timing, errors,
source transactions, and output materializations. Use deterministic code for repeatable shaping and keep model-based
interpretation in a separately metered, reviewable step.

The project's **Transforms** tab lists every transform, and curated templates
cover the common shapes (deduplicate by column, filter then aggregate, join
two tables) so a new transform starts from working SQL you edit rather than a
blank editor.

<AnnotatedScreenshot
  src="/img/data-integration/transform-templates.png?v=0f4e08f0d1a5"
  width={688}
  alt="The transform templates dialog showing deduplication, aggregation, and join recipes."
  caption="Templates create an editable SQL transform; the source is yours to change after creation."
  callouts={[
    {label: "Curated recipes", x: 4.506, y: 18.750, width: 90.407, height: 20.122},
  ]}
/>

## From table to Ontology

An approved tabular mapping defines object identity, display name, property columns, relationships, and provenance
mode. Materialization reads an exact table snapshot and records a run. It can create or update objects and links while
retaining the source row locator used for each result.

Retiring a mapping stops its refreshes and keeps its objects and history. Approving a replacement for the same
table, object type, and row filter can refresh those existing objects with their identities and human profile
edits preserved. Restore the intended table transaction before rebuilding a mapping from older source data.
When a mapped source cell becomes null or blank, its generated property is cleared on the next materialization.
Human profile corrections still take precedence, and properties outside the mapping remain unchanged.

Continue with [Ontology](./ontology.md) to define the operational layer.

## Import and validate a table

Use this acceptance sequence for every structured source, whether it arrived through upload, connector, or transform:

1. Open the resulting table and record its stable table ID and live transaction ID.
2. Compare the displayed row count to the source. A UI preview may show a bounded window, but the durable row count
   and full-value path must represent the complete ingest.
3. Review every column name and inferred type. Dates, leading-zero identifiers, nullable numbers, and mixed boolean
   values are common inference failures.
4. Choose a stable source key. If the source has no durable identity, add one in a deterministic transform rather than
   relying on row position.
5. Re-ingest the same bounded input and confirm the table advances or deduplicates according to the chosen contract
   without creating a second logical dataset.
6. Inspect lineage for the new transaction before mapping it into the Ontology.

The expected result is one table asset with an immutable current snapshot, complete rows, explicit schema, source
identity, content metadata, and a live transaction that downstream mappings can cite exactly.

## Design a repeatable transform

Pin inputs to project assets, make output ordering and keys deterministic, and fail visibly on missing required
columns. A transform should not silently substitute empty data or truncate output to satisfy a preview limit. Run it
twice against the same input and compare schema, row identity, and content hash before scheduling it.

On Lodge Free, SQL and Python transform runtime share the monthly compute allowance. Large joins and unbounded Python
loops should be reduced at the source or moved to a plan sized for the workflow; retrying the same expensive failure
still consumes measured work.

## Common failures

| Symptom | Meaning | Response |
| --- | --- | --- |
| Row count is unexpectedly low | Source filter, parse failure, or incomplete paging | Compare connector/upload diagnostics and full source range; do not approve a mapping yet |
| Identifier lost leading zeros | Numeric inference was wrong | Re-import or transform the key as text before materialization |
| Schema changed after sync | Source drift changed columns or types | Review the schema diff and repair downstream mappings before activating the new snapshot |
| Duplicate logical rows | The source key or retry contract is unstable | Define deterministic identity and rebuild from a clean source transaction |
| Transform failed after partial work | Run did not reach a successful materialization | Inspect the run error; only terminal successful output may become live |

See [projects and assets](../getting-started/projects-and-assets.md) and
the [interchange-format matrix](../interop-matrix.md).
