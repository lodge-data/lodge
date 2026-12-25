# Amazon Redshift connector

The Amazon Redshift connector reads one table from a provisioned cluster or a
serverless workgroup over TLS, and can insert rows into the same table.

## 1. Before you start

1. Make the endpoint reachable from your Lodge server: allow connections from your Lodge server's outbound address in the
   security group.
2. Create a database user for Lodge and give it access to the one table:

```sql
CREATE USER lodge_reader PASSWORD '<a long random password>';
GRANT USAGE ON SCHEMA public TO lodge_reader;
GRANT SELECT ON public.orders TO lodge_reader;
```

The connector signs in with a database user and password. IAM sign-in is not
supported.

## 2. Add the connector

In Lodge, choose **Add connector** and select **Amazon Redshift**.

| Field | Required | Notes |
|---|---:|---|
| Managed database hostname | Yes | Ends in `.redshift.amazonaws.com` or `.redshift-serverless.amazonaws.com`, without the port or database name. |
| Database | Yes |  |
| Schema | Yes | For example `public`. |
| Table | Yes |  |
| Unique row key column | Yes | A column whose value is different on every row and never null. |
| Database user | Yes |  |
| Port | No | Defaults to 5439. |
| Database password | Yes |  |
| Service CA certificate (PEM) | No | Root certificates that sign the database's certificate. When empty, Lodge uses the public certificate authorities it ships with. |

Then choose who may use the connection, review, and connect. See
[account access](account-access.md).

## 3. Sync behavior

Add the connection to a pipeline and run it manually or on a schedule. The rows
go into a table named **Amazon Redshift `<table>`**. Each sync reads the whole table in key
order and updates rows by the key, so a repeated sync does not add duplicates.
Rows deleted at the source stay in Lodge. Create one connection per table.

- The key must be a single value on every row, never null and never repeated. A
  sync stops with an error if it finds a row that breaks this.
- Nested values are stored as JSON text, binary values as base64, and decimals as
  text. The complete row is kept in `_lodge_source_json`.
- Connecting times out after 15 seconds.

## 4. Insert rows

To add a row, use **Write to a connected app** with the record type **Row** and
**Create**. The database user needs `INSERT` on the table.
The record is a set of column names and values. It must include the key column,
and each value must be text, a number, true or false, or null. This connector
does not update or delete rows.

If Amazon Redshift does not confirm a write, Lodge does not send it again. Check Amazon Redshift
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

References: [Redshift TLS connections](https://docs.aws.amazon.com/redshift/latest/mgmt/connecting-ssl-support.html), which also
links the current AWS certificate bundle.
