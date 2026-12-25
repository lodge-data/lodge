# PostgreSQL connector

The PostgreSQL connector reads one table into Lodge over verified TLS, and can
insert rows into the same table. It works with Amazon RDS and Aurora, Azure Database
for PostgreSQL, Google Cloud SQL, and any other PostgreSQL server with a public
address.

To read several tables with an incremental cursor, use
[Postgres (read-only)](postgres.md).

## 1. Before you start

1. Allow connections from your Lodge server's outbound address in the database's
   firewall or security group.
2. Create a user for Lodge and give it access to the one table:

```sql
CREATE ROLE lodge_reader LOGIN PASSWORD '<a long random password>';
GRANT CONNECT ON DATABASE appdb TO lodge_reader;
GRANT USAGE ON SCHEMA public TO lodge_reader;
GRANT SELECT ON public.orders TO lodge_reader;
```

3. Get the root certificate for the server if a public authority did not sign it.
   For Amazon RDS and Aurora, use the
   [AWS certificate bundle](https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/UsingWithRDS.SSL.html).
   For Cloud SQL, download the
   [server CA certificate](https://docs.cloud.google.com/sql/docs/postgres/authorize-ssl).

Lodge always checks that the certificate matches the hostname (`verify-full`). A
Cloud SQL instance that uses the default per-instance CA has no DNS name in its
certificate unless Private Service Connect is on. Use its shared CA or
customer-managed CA option.

## 2. Add the connector

In Lodge, choose **Add connector** and select **PostgreSQL**.

| Field | Required | Notes |
|---|---:|---|
| Managed database hostname | Yes | A DNS name in lower case. An IP address does not pass the certificate check unless the certificate names it. |
| Database | Yes |  |
| Schema | Yes | For example `public`. |
| Table | Yes |  |
| Unique row key column | Yes | A column whose value is different on every row and never null. |
| Database user | Yes |  |
| Port | No | Defaults to 5432. |
| Database password | Yes |  |
| Service CA certificate (PEM) | No | Root certificates that sign the database's certificate. When empty, Lodge uses the public certificate authorities it ships with. |

Then choose who may use the connection, review, and connect. See
[account access](account-access.md).

## 3. Sync behavior

Add the connection to a pipeline and run it manually or on a schedule. The rows
go into a table named **PostgreSQL `<table>`**. Each sync reads the whole table in key
order and updates rows by the key, so a repeated sync does not add duplicates.
Rows deleted at the source stay in Lodge. Create one connection per table.

- The key must be a single value on every row, never null and never repeated. A
  sync stops with an error if it finds a row that breaks this.
- Nested values are stored as JSON text, binary values as base64, and decimals as
  text. The complete row is kept in `_lodge_source_json`.
- Connecting times out after 15 seconds and a query after 60 seconds. An index on
  the key column helps large tables finish in time.

## 4. Insert rows

To add a row, use **Write to a connected app** with the record type **Row** and
**Create**. The database user needs `INSERT` on the table.
The record is a set of column names and values. It must include the key column,
and each value must be text, a number, true or false, or null. This connector
does not update or delete rows.

If the database does not confirm a write, Lodge does not send it again. Check the database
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

**"Use a publicly reachable PostgreSQL endpoint."**
A server outside RDS, Azure Database and Cloud SQL must resolve to public addresses
only.

References: [PostgreSQL TLS modes](https://www.postgresql.org/docs/current/libpq-ssl.html).
