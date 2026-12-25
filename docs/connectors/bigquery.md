# Google BigQuery connector

The BigQuery connector reads one table into Lodge, and can insert rows into the
same table.

## 1. Before you start

You need a Google OAuth access token for an account with:

- **BigQuery Job User** (`roles/bigquery.jobUser`) on the project, to run queries.
- **BigQuery Data Viewer** (`roles/bigquery.dataViewer`) on the table or its dataset,
  to read it.

`gcloud auth print-access-token` prints a token for the signed-in account. Google
access tokens last one hour by default, and Lodge does not refresh them. Replace
the token before each run that starts after it expires. For a source that must run
unattended on a schedule, plan for this limit.

## 2. Add the connector

In Lodge, choose **Add connector** and select **Google BigQuery**.

| Field | Required | Notes |
|---|---:|---|
| Google Cloud project ID | Yes | The project that holds the dataset. Queries also run in this project. |
| Dataset | Yes |  |
| Table | Yes |  |
| Unique row key column | Yes | A column whose value is different on every row and never null. |
| Google OAuth access token | Yes | Lodge does not refresh it. Replace it before it expires. |

Then choose who may use the connection, review, and connect. See
[account access](account-access.md).

## 3. Sync behavior

Add the connection to a pipeline and run it manually or on a schedule. The rows
go into a table named **Google BigQuery `<table>`**. Each sync reads the whole table in key
order and updates rows by the key, so a repeated sync does not add duplicates.
Rows deleted at the source stay in Lodge. Create one connection per table.

- The key must be a single value on every row, never null and never repeated. A
  sync stops with an error if it finds a row that breaks this.
- Nested values are stored as JSON text, binary values as base64, and decimals as
  text. The complete row is kept in `_lodge_source_json`.
- A query job stops after 60 seconds. Every sync queries the whole table, which
  BigQuery bills as a normal query.

## 4. Insert rows

To add a row, use **Write to a connected app** with the record type **Row** and
**Create**. The account needs
**BigQuery Data Editor** (`roles/bigquery.dataEditor`) on the table or its dataset.
The record is a set of column names and values. It must include the key column,
and each value must be text, a number, true or false, or null. This connector
does not update or delete rows.

If Google BigQuery does not confirm a write, Lodge does not send it again. Check Google BigQuery
before starting a new one.

## Troubleshooting

**"Warehouse check failed … Verify SELECT access."**
The message includes the type of the underlying error. Check the names, the
credential, and read permission on the table.

**"The table must have distinct column names and the configured key."**
The key column name must match the column exactly, including upper and lower case.

**"Use a BigQuery name containing letters, numbers, underscores or hyphens."**
Project, dataset, table and column names with other characters are not supported.

References: [BigQuery roles](https://cloud.google.com/bigquery/docs/access-control),
[print-access-token](https://cloud.google.com/sdk/gcloud/reference/auth/print-access-token).
