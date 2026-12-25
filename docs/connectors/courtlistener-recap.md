# CourtListener RECAP connector

The CourtListener RECAP connector ingests PACER/RECAP data from the
CourtListener REST API into Lodge documents. It is designed for broad
legal-research corpora: you can pull actual RECAP document text when it
is available, or ingest docket, party, and attorney records as readable
JSON-backed documents.

## 1. Choose a resource

The connector supports these CourtListener PACER/RECAP resources:

| Resource | CourtListener endpoint | Lodge output |
|---|---|---|
| `recap_documents` | `/api/rest/v4/recap-documents/` | One Lodge document per RECAP document, using `plain_text` when available. |
| `docket_entries` | `/api/rest/v4/docket-entries/` | One Lodge document per docket entry, including nested RECAP document metadata. |
| `dockets` | `/api/rest/v4/dockets/` | One Lodge document per docket record. |
| `parties` | `/api/rest/v4/parties/` | One Lodge document per party record. |
| `attorneys` | `/api/rest/v4/attorneys/` | One Lodge document per attorney record. |

## 2. Add CourtListener filters

Use the connector's filter fields to target the corpus. Common filters
are exposed as normal inputs:

| Field | What it does |
|---|---|
| **Court ID** | Filters to a CourtListener court code such as `dcd`, `ca9`, or `scotus`. |
| **Docket ID** | Pulls records for a specific CourtListener docket. |
| **Docket number** | Filters by the court docket number. |
| **Case name contains** | Searches case names for the text you enter. |
| **Docket entry ID** | Pulls one docket entry or documents attached to it. |
| **RECAP document ID** | Pulls a specific RECAP document. |
| **PACER document ID** and **PACER document IDs** | Pulls one or more PACER document IDs. |
| **Document number** and **Attachment number** | Filters filings within a docket. |
| **Modified / filed date fields** | Restricts records by CourtListener dates. |

For less common CourtListener filters, use **Advanced CourtListener
filters**. Add the API filter name in a `Filter name` input and the value
in the matching `Filter value` input. For example:

- Filter name: `docket_entry__docket__court`
- Filter value: `dcd`
- Filter name: `date_modified__gte`
- Filter value: `2026-01-01`

Do not include pagination keys such as `cursor`, `page`, or `page_size`;
Lodge manages pagination and caps each run with **Maximum records per sync**.

## 3. Credentials

CourtListener's PACER/RECAP REST endpoints require a CourtListener API
token. Add it in the **CourtListener API token** credential field.

## 4. Sync behavior

Each sync:

1. Calls the selected CourtListener endpoint with your query params.
2. Follows CourtListener pagination until the record cap is reached.
3. Emits each result as a Lodge document.
4. Advances an incremental cursor from `date_modified` when the endpoint
   includes that field.

For `recap_documents`, keep **Include document plain text** enabled to
use CourtListener's extracted filing text. If a record lacks
`plain_text`, Lodge still ingests the metadata payload so the object is
visible and searchable.

## Troubleshooting

**The connector pulls too much data.**
Add more CourtListener filters and reduce **Maximum records per sync**.

**Records are metadata-only.**
Some RECAP objects do not include extracted text. For filings, prefer the
`recap_documents` resource and keep `include_plain_text` enabled.

**CourtListener rejects the query.**
Check the filter names against the CourtListener REST API documentation
for the selected endpoint.
