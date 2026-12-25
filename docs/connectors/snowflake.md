# Snowflake connector

The Snowflake connector reads one table into Lodge through a warehouse you
choose, and can insert rows into the same table.

## 1. Before you start

You need:

- The account identifier in the form `organization-account`. In Snowflake, run
  `SELECT CURRENT_ORGANIZATION_NAME() || '-' || CURRENT_ACCOUNT_NAME();`.
- A warehouse the connection may use.
- An OAuth access token for a role that can use the warehouse, database and
  schema and select from the table. Snowflake's
  [custom client guide](https://docs.snowflake.com/en/user-guide/oauth-custom)
  explains how to register a client that can request tokens.

## 2. Add the connector

In Lodge, choose **Add connector** and select **Snowflake**.

| Field | Required | Notes |
|---|---:|---|
| Organization-account identifier | Yes | For example `myorg-account1`, without `.snowflakecomputing.com`. The older account locator format is refused. |
| Warehouse name | Yes | The warehouse that runs the queries. |
| Database | Yes |  |
| Schema | Yes |  |
| Table | Yes |  |
| Unique row key column | Yes | A column whose value is different on every row and never null. |
| OAuth access token | Yes | Lodge does not refresh it. Replace it before it expires. |

Then choose who may use the connection, review, and connect. See
[account access](account-access.md).

## 3. Sync behavior

Add the connection to a pipeline and run it manually or on a schedule. The rows
go into a table named **Snowflake `<table>`**. Each sync reads the whole table in key
order and updates rows by the key, so a repeated sync does not add duplicates.
Rows deleted at the source stay in Lodge. Create one connection per table.

- The key must be a single value on every row, never null and never repeated. A
  sync stops with an error if it finds a row that breaks this.
- Nested values are stored as JSON text, binary values as base64, and decimals as
  text. The complete row is kept in `_lodge_source_json`.
- A query stops after 60 seconds.

## 4. Insert rows

To add a row, use **Write to a connected app** with the record type **Row** and
**Create**. The role needs `INSERT` on the table.
The record is a set of column names and values. It must include the key column,
and each value must be text, a number, true or false, or null. This connector
does not update or delete rows.

If Snowflake does not confirm a write, Lodge does not send it again. Check Snowflake
before starting a new one.

## Troubleshooting

**"Warehouse check failed … Verify SELECT access."**
The message includes the type of the underlying error. Check the names, the
credential, and read permission on the table.

**"The table must have distinct column names and the configured key."**
The key column name must match the column exactly, including upper and lower case.

**A table or column that exists is not found.**
Lodge quotes every name, so upper and lower case must match. Snowflake stores names
created without quotes in upper case, for example `ORDERS`.

References: [Snowflake account identifiers](https://docs.snowflake.com/en/user-guide/admin-account-identifier),
[Python connector](https://docs.snowflake.com/en/developer-guide/python-connector/python-connector-connect).
