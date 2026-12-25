# Airtable connector

The Airtable connector reads base metadata through Airtable's
native HTTP API and ingests the resulting records as documents. Sync catalogs accessible bases. Connected-app actions can create a record or
update selected fields by record ID. Choose the base and table IDs and supply
field names or IDs mapped to Airtable cell values. These actions require a
base editor with the data.records:write scope and an explicit Lodge write grant.

## Connect

Choose **Airtable** in connector setup, select who may use the account, and click
**Sign in with Airtable**. In Airtable, choose the bases or workspaces Lodge may
access. Back in Lodge, select bases by name and review the connection.
The account token stays encrypted on the server and is refreshed automatically.
See [account access](account-access.md) for sharing, policy, and revocation.

The source requires `schema.bases:read`. Lodge operators configure the OAuth app
once; users do not create personal access tokens. Existing PAT-backed project
connections continue to work until explicitly reconnected.

**Base limit** remains an advanced sync setting and defaults to 100.

## Sync behavior

Airtable currently emits document records, not DataTables. On sync, the
connector calls Airtable's metadata API, filters to the configured base
IDs when provided, caps the run at the configured base limit, and routes
the resulting base metadata through Lodge's document pipeline.

Downstream, document syncs can create chunks, vectors, citations, and
ontology entities when those services are enabled for the project.

The sync preview lists a bounded sample of bases the connector can see
with the current token and settings. Preview does not download table
data or write Lodge assets.

## Troubleshooting

**The connector returns an authentication error.**
Reconnect the account and authorize the base or workspace you want to connect.

**Expected bases are missing.**
Check the token's Airtable scope. Airtable tokens are explicitly scoped;
Lodge can only see bases included in the token grant.
