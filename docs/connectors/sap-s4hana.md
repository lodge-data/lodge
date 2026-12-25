# SAP S/4HANA Cloud connector

The SAP S/4HANA Cloud connector reads purchase orders into Lodge and can create new
ones. It uses SAP's OData V4 purchase order service.

## 1. Before you start

Ask your SAP administrator for:

- The API system name: the part of your API address before `.s4hana.cloud.sap`.
- Access to the purchase order service (`API_PURCHASEORDER_2`) for a communication
  user.
- A bearer token the service accepts. Support for OAuth differs between SAP APIs, so
  confirm this for your system. Lodge does not support user name and password
  sign-in here.

Lodge does not refresh the token. Replace it before it expires.

## 2. Add the connector

In Lodge, choose **Add connector** and select **SAP S/4HANA Cloud**.

| Field | Required | Notes |
|---|---:|---|
| API system name | Yes | Lower-case letters, numbers and hyphens, without `.s4hana.cloud.sap`. |
| Procurement API bearer token | Yes | The token from step 1. |

Then choose who may use the connection, review, and connect. See
[account access](account-access.md).

## 3. Sync behavior

Add the connection to a pipeline and run it manually or on a schedule. Purchase orders go
into a table named **SAP S/4HANA Cloud purchase orders**, keyed by `PurchaseOrder`.
Lodge reads order headers. Items are not included.

Each sync reads every order the user can see and updates rows by order number.
Records deleted at the
source stay in Lodge. Nested values are stored as JSON text, and the complete record is kept in
`_lodge_source_json`. A response over 32 MiB or a request over 30 seconds fails
the sync.

## 4. Create purchase orders

Use **Write to a connected app** with the record type **Purchase order** and
**Create**. `order` is the request body SAP expects, with the header and its items.
Your SAP configuration decides which fields are required. Lodge does not change or
cancel orders.

If SAP does not confirm a write, Lodge does not send it again. Check SAP
before starting a new one.

## Troubleshooting

**HTTP 401 or 403.**
The token expired, or its user may not read these records. Replace the token or fix
the user's permissions.

**"SAP did not grant a write session."**
SAP did not return a CSRF token, so nothing was sent. Check that the user may create
purchase orders through this service.

References: [purchase order service](https://api.sap.com/api/CE_PURCHASEORDER_0001/overview).
