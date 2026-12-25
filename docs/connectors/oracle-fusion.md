# Oracle Fusion Cloud ERP connector

The Oracle Fusion connector reads purchase requisition headers into Lodge and can
create new headers. Requisition lines and distributions are not included.

## 1. Before you start

You need the application hostname, which ends in `.oraclecloud.com`, and an OAuth
bearer token for a user of the Procurement REST API.

Oracle limits what the user sees. With **Manage Requisition**
(`POR_MANAGE_REQUISITION_PRIV`), the API returns only requisitions that user
prepared, in business units the user can access. Oracle's **Procurement REST
Service Duty** gives an integration user access to all procurement data. See
[roles and privileges](https://docs.oracle.com/en/cloud/saas/procurement/25d/fapra/Roles_and_Privileges.html).

Lodge does not refresh the token. Replace it before it expires.

## 2. Add the connector

In Lodge, choose **Add connector** and select **Oracle Fusion Cloud ERP**.

| Field | Required | Notes |
|---|---:|---|
| Fusion application hostname | Yes | The address you use for Fusion, without `https://` or anything after `.oraclecloud.com`. |
| OAuth bearer token | Yes | The token from step 1. |

Then choose who may use the connection, review, and connect. See
[account access](account-access.md).

## 3. Sync behavior

Add the connection to a pipeline and run it manually or on a schedule. Headers go into a
table named **Oracle Fusion Cloud ERP purchase requisitions**, keyed by
`RequisitionHeaderId`.

Each sync reads every header the user can see, 100 at a time, and updates rows by ID.
Records deleted at the
source stay in Lodge. Nested values are stored as JSON text, and the complete record is kept in
`_lodge_source_json`. A response over 32 MiB or a request over 30 seconds fails
the sync.

## 4. Create requisition headers

Use **Write to a connected app** with the record type **Purchase requisition header**
and **Create**.

| Field | Required | Notes |
|---|---:|---|
| `RequisitioningBUId` | Yes | Business unit ID. |
| `PreparerId` | Yes | Person ID of the preparer. Oracle requires it to match the user who owns the token. |
| `Description` | No | Text. |
| `Justification` | No | Text. |

Lodge does not add lines to the requisition or submit it.

If Oracle does not confirm a write, Lodge does not send it again. Check Oracle
before starting a new one.

## Troubleshooting

**HTTP 401 or 403.**
The token expired, or its user may not read these records. Replace the token or fix
the user's permissions.

**Requisitions prepared by other people are missing.**
Check the user's privileges in step 1.

References: [purchase requisitions REST resource](https://docs.oracle.com/en/cloud/saas/procurement/26d/fapra/api-purchase-requisitions.html).
