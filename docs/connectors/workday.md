# Workday connector

The Workday connector reads one single-instance custom object for the business
objects you list, and can update its fields. It does not read standard Workday
records. Workday's REST API
[does not support effective-dated custom objects](https://doc.workday.com/admin-guide/en-us/manage-workday/tenant-configuration/custom-objects-and-labels/dan1370797810638.html).

## 1. Before you start

Ask your Workday administrator for:

- The hostname of your tenant's REST API. It ends in `.workday.com`,
  `.myworkday.com` or `.workdayservices.com`.
- The tenant name.
- The web service alias of the custom object.
- The Workday ID or typed reference ID of each business object to read, such as
  `Employee_ID=1234`.
- An access token from an API client whose scope covers the custom object's security
  domains, for a user who can view the object, and modify it if Lodge will update it.

Lodge does not refresh the token. Replace it before it expires.

## 2. Add the connector

In Lodge, choose **Add connector** and select **Workday**.

| Field | Required | Notes |
|---|---:|---|
| Tenant API hostname | Yes | Without `https://`. |
| Tenant name | Yes |  |
| Single-instance custom object web service alias | Yes |  |
| Business object IDs or typed reference IDs | Yes | One or more. Lodge reads and writes only these. |
| Workday API access token | Yes | The token from step 1. |

Then choose who may use the connection, review, and connect. See
[account access](account-access.md).

## 3. Sync behavior

Add the connection to a pipeline and run it manually or on a schedule. The objects go into a
table named **Workday `<alias>`**, keyed by the custom object's `id`. Each sync makes
one request per listed ID and updates rows by `id`. A sync fails if any listed ID
has no custom object to return.

Nested values are stored as JSON text, and the complete record is kept in
`_lodge_source_json`. A response over 32 MiB or a request over 30 seconds fails
the sync.

## 4. Update fields

Use **Write to a connected app** with the record type **Single-instance custom
object** and **Update**. `parent` is one of the IDs on the connection, written the same
way. `fields` holds the custom field names and values.

If Workday does not confirm a write, Lodge does not send it again. Check Workday
before starting a new one.

## Troubleshooting

**HTTP 401 or 403.**
The token expired, or its user may not read these records. Replace the token or fix
the user's permissions.

**HTTP 404.**
Check the alias and that every listed ID exists and has the custom object.

**"The Workday parent is outside this connection."**
Add the ID to the connection before writing to it.

References: [Workday custom object REST API](https://developer.workday.com/documentation/vjs1621308998420/CustomObjectSingleInstanceRESTAPIs).
