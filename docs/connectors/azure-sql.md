# Azure SQL Database connector

The Azure SQL Database connector reads one table into Lodge over TLS, and can
insert rows into the same table.

## 1. Before you start

1. Allow connections from your Lodge server's outbound address in the
   [server's firewall rules](https://learn.microsoft.com/en-us/azure/azure-sql/database/firewall-configure).
2. Create a database user for Lodge and give it access to the one table. Run this
   in the database, with your own names and password:

```sql
CREATE USER lodge_reader WITH PASSWORD = '<a long random password>';
GRANT SELECT ON OBJECT::dbo.orders TO lodge_reader;
```

The connector signs in with a database user and password. Microsoft Entra sign-in
is not supported.

## 2. Add the connector

In Lodge, choose **Add connector** and select **Azure SQL Database**.

| Field | Required | Notes |
|---|---:|---|
| Managed database hostname | Yes | Ends in `.database.windows.net`. |
| Database | Yes |  |
| Schema | Yes | For example `dbo`. |
| Table | Yes |  |
| Unique row key column | Yes | A column whose value is different on every row and never null. |
| Database user | Yes |  |
| Port | No | Defaults to 1433. |
| Database password | Yes |  |
| Service CA certificate (PEM) | No | Root certificates that sign the database's certificate. When empty, Lodge uses the public certificate authorities it ships with. |

Then choose who may use the connection, review, and connect. See
[account access](account-access.md).

## 3. Sync behavior

Add the connection to a pipeline and run it manually or on a schedule. The rows
go into a table named **Azure SQL Database `<table>`**. Each sync reads the whole table in key
order and updates rows by the key, so a repeated sync does not add duplicates.
Rows deleted at the source stay in Lodge. Create one connection per table.

- The key must be a single value on every row, never null and never repeated. A
  sync stops with an error if it finds a row that breaks this.
- Nested values are stored as JSON text, binary values as base64, and decimals as
  text. The complete row is kept in `_lodge_source_json`.
- Sign-in times out after 15 seconds and a query after 60 seconds.

## 4. Insert rows

To add a row, use **Write to a connected app** with the record type **Row** and
**Create**. The database user needs `INSERT` on the table.
The record is a set of column names and values. It must include the key column,
and each value must be text, a number, true or false, or null. This connector
does not update or delete rows.

If Azure SQL Database does not confirm a write, Lodge does not send it again. Check Azure SQL Database
before starting a new one.

## Troubleshooting

**"Warehouse check failed … Verify SELECT access."**
The message includes the type of the underlying error. Check the names, the
credential, and read permission on the table.

**"The table must have distinct column names and the configured key."**
The key column name must match the column exactly, including upper and lower case.

**The check fails with a certificate error.**
The hostname must match the server's certificate, and its root certificate must be
trusted. Paste the provider's root certificates into **Service CA certificate**.

References: [Azure SQL connection guide](https://learn.microsoft.com/en-us/azure/azure-sql/database/connect-query-content-reference-guide).
