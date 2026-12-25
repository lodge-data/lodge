# Databricks SQL connector

The Databricks SQL connector reads one table into Lodge through a SQL warehouse,
and can insert rows into the same table.

## 1. Before you start

You need:

- The server hostname and warehouse ID. Open the SQL warehouse in Databricks and
  its **Connection details** tab. The warehouse ID is the last part of the HTTP
  path, after `/sql/1.0/warehouses/`.
- A personal access token for a user who can use the warehouse.
- For a Unity Catalog table, `SELECT` on the table, `USE SCHEMA` on its schema and
  `USE CATALOG` on its catalog.

## 2. Add the connector

In Lodge, choose **Add connector** and select **Databricks SQL**.

| Field | Required | Notes |
|---|---:|---|
| Workspace server hostname | Yes | Ends in `cloud.databricks.com`, `azuredatabricks.net` or `gcp.databricks.com`, without `https://`. |
| SQL warehouse ID | Yes | The ID, not the warehouse name. |
| Catalog | Yes |  |
| Schema | Yes |  |
| Table | Yes |  |
| Unique row key column | Yes | A column whose value is different on every row and never null. |
| Personal access token | Yes | Lodge does not refresh it. Replace it before it expires. |

Then choose who may use the connection, review, and connect. See
[account access](account-access.md).

## 3. Sync behavior

Add the connection to a pipeline and run it manually or on a schedule. The rows
go into a table named **Databricks SQL `<table>`**. Each sync reads the whole table in key
order and updates rows by the key, so a repeated sync does not add duplicates.
Rows deleted at the source stay in Lodge. Create one connection per table.

- The key must be a single value on every row, never null and never repeated. A
  sync stops with an error if it finds a row that breaks this.
- Nested values are stored as JSON text, binary values as base64, and decimals as
  text. The complete row is kept in `_lodge_source_json`.
- A request to the warehouse times out after 60 seconds.

## 4. Insert rows

To add a row, use **Write to a connected app** with the record type **Row** and
**Create**. For a Unity Catalog table the user also needs `MODIFY`.
The record is a set of column names and values. It must include the key column,
and each value must be text, a number, true or false, or null. This connector
does not update or delete rows.

If Databricks SQL does not confirm a write, Lodge does not send it again. Check Databricks SQL
before starting a new one.

## Troubleshooting

**"Warehouse check failed … Verify SELECT access."**
The message includes the type of the underlying error. Check the names, the
credential, and read permission on the table.

**"The table must have distinct column names and the configured key."**
The key column name must match the column exactly, including upper and lower case.

References: [Python SQL connector](https://docs.databricks.com/aws/en/dev-tools/python-sql-connector),
[Unity Catalog privileges](https://docs.databricks.com/aws/en/data-governance/unity-catalog/manage-privileges/privileges).
