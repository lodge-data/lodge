# NetSuite connector

The NetSuite connector reads purchase orders into Lodge through SuiteTalk REST web
services. It can create purchase orders and change the memo on an existing one.

## 1. Before you start

1. In NetSuite, go to **Setup > Company > Setup Tasks > Enable Features**. Enable
   **REST Web Services** and **OAuth 2.0** on the SuiteCloud subtab.
2. Give a role the **REST Web Services** and **Log in using OAuth 2.0 Access Tokens**
   permissions and access to purchase orders. Oracle advises against using the
   Administrator role.
3. Create an integration record with the REST web services scope and get an OAuth 2.0
   access token for a user with that role. See
   [OAuth 2.0 for REST web services](https://docs.oracle.com/en/cloud/saas/netsuite/ns-online-help/section_157780312610.html).

Lodge does not refresh the token. Replace it before it expires.

## 2. Add the connector

In Lodge, choose **Add connector** and select **NetSuite**.

| Field | Required | Notes |
|---|---:|---|
| NetSuite account ID | Yes | Include any sandbox suffix, for example `1234567_SB1`. |
| SuiteTalk OAuth bearer token | Yes | The access token from step 1. |

Then choose who may use the connection, review, and connect. See
[account access](account-access.md).

## 3. Sync behavior

Add the connection to a pipeline and run it manually or on a schedule. Orders go into a table
named **NetSuite purchase orders**, keyed by the internal `id`, with their sublists.

Each sync lists every order the user can see, then requests each one, so a sync makes
at least one request per order. Rows are updated by `id`. Records deleted at the
source stay in Lodge.
Nested values are stored as JSON text, and the complete record is kept in
`_lodge_source_json`. A response over 32 MiB or a request over 30 seconds fails
the sync.

## 4. Write to NetSuite

Use **Write to a connected app** with the record type **Purchase order**.

- **Create**: `order` is the SuiteTalk request body. It must include the vendor as
  `{"entity": {"id": "<vendor ID>"}}` and usually needs lines and any fields your
  account requires.
- **Update**: `id` is the internal order ID and `memo` is the new memo. Other fields
  cannot be changed.

If NetSuite does not confirm a write, Lodge does not send it again. Check NetSuite
before starting a new one.

## Troubleshooting

**HTTP 401 or 403.**
The token expired, or its user may not read these records. Replace the token or fix
the user's permissions.

**"NetSuite returned a partial purchase order sublist."**
An order has more lines than NetSuite returned in one response. Lodge stops the sync
so the order is not stored incomplete.

References: [REST web services setup](https://docs.oracle.com/en/cloud/saas/netsuite/ns-online-help/article_5085602973.html),
[purchase order record](https://docs.oracle.com/en/cloud/saas/netsuite/ns-online-help/article_161165602348.html).
