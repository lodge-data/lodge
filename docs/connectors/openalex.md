# OpenAlex connector

The OpenAlex connector searches OpenAlex works, ingests works as
documents, and can also materialize normalized tables and a network
mapping for authors, works, venues, and relationships.

## 1. Decide the corpus

No credentials are required. Configure a bounded search:

| Field | Required | Default | Notes |
|---|---:|---|---|
| Query | Yes | `artificial intelligence governance` | OpenAlex works search query. |
| From year | No | `2020` | Earliest publication year. |
| To year | No | Current configured default | Latest publication year. |
| Max works | Yes | `50` | Maximum works fetched in one sync. |
| Institution ID | No | Blank | Optional OpenAlex institution ID such as `I27837315`. |
| Topic ID | No | Blank | Optional OpenAlex topic ID. |
| Mailto | No | Blank | Optional email for polite API usage. |
| Create tables | No | `true` | When on, sync also creates typed tables and network mappings. |

## 2. Add the connector

In Lodge, go to **Admin -> Connectors -> Add connector** and choose
**OpenAlex**.

## 3. Sync behavior

Every sync emits document records for works. With `create_tables=true`,
the same batch is also normalized into tables and a network mapping so
operators can inspect authors, venues, works, and citation-like
relationships as structured assets.

If `create_tables=false`, OpenAlex behaves as a document-only source.

## Troubleshooting

**The corpus is too large.**
Lower `max_works`, add an institution or topic filter, or narrow the
query and year range.

**Tables are missing.**
Confirm `create_tables` is enabled. The document path still runs when
table creation is disabled.

