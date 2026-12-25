# Azure Cosmos DB for NoSQL connector

The Cosmos DB connector reads the documents in one container into Lodge, and can
create new items in it. It works with Cosmos DB for NoSQL accounts.

## 1. Before you start

Open the Cosmos DB account in the Azure portal, open **Keys**, and copy the primary
or secondary key. If the account limits network access, allow your Lodge server's
outbound address.

Lodge signs in with the account key. An account with
[key-based authentication disabled](https://learn.microsoft.com/en-us/azure/cosmos-db/nosql/security/how-to-disable-key-based-authentication)
cannot be connected.

## 2. Add the connector

In Lodge, choose **Add connector** and select **Azure Cosmos DB for NoSQL**.

| Field | Required | Notes |
|---|---:|---|
| Account name | Yes | The part of the address before `.documents.azure.com`. |
| Database | Yes |  |
| Container | Yes |  |
| Cosmos DB account key | Yes | A key gives access to the whole account. Lodge uses it only for the chosen container. |

Then choose who may use the connection, review, and connect. See
[account access](account-access.md).

## 3. Sync behavior

Add the connection to a pipeline and run it manually or on a schedule. The documents go
into a table named **Azure Cosmos DB for NoSQL `<container>`** with one row per
document: `id` holds the resource ID Cosmos DB assigns (`_rid`), and `document`
holds the whole document as JSON.

Each sync reads the whole container and updates rows by `id`. Records deleted at the
source stay in Lodge.
A full read uses request units on your account every time.

## 4. Create items

Use **Write to a connected app** with the record type **Item** and **Create**. The
record is the complete document. It needs a text `id` and the container's partition
key. Existing items are not replaced, updated or deleted.

If Cosmos DB does not confirm a write, Lodge does not send it again. Check Cosmos DB
before starting a new one.

## Troubleshooting

**"Cannot read the selected collection."**
The message includes the type of the underlying error. Check the account name, key,
database and container names, and the account's network settings.

References: [Cosmos DB for NoSQL](https://learn.microsoft.com/en-us/azure/cosmos-db/nosql/),
[rotating account keys](https://learn.microsoft.com/en-us/azure/cosmos-db/how-to-rotate-keys).
