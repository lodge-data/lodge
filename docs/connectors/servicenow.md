# ServiceNow connector

The ServiceNow connector reads incidents into Lodge through the Table API and can
create new incidents. It does not read other tables.

## 1. Get an access token

1. Choose a ServiceNow user for Lodge that can read incidents, and create them if
   Lodge will open incidents.
2. Create an
   [OAuth endpoint for external clients](https://www.servicenow.com/docs/r/platform-security/authentication/t_CreateEndpointforExternalClients.html)
   and get an access token for that user.

ServiceNow access tokens last 30 minutes by default. The endpoint's access token
lifespan sets the time. Lodge does not refresh the token, so replace it before it
expires.

## 2. Add the connector

In Lodge, choose **Add connector** and select **ServiceNow**.

| Field | Required | Notes |
|---|---:|---|
| Tenant hostname | Yes | For example `acme.service-now.com`, without `https://`. |
| OAuth bearer token | Yes | The access token from step 1. |

Then choose who may use the connection, review, and connect. See
[account access](account-access.md).

## 3. Sync behavior

Add the connection to a pipeline and run it manually or on a schedule. Incidents go into a
table named **ServiceNow incidents**, keyed by `sys_id`, with every field the Table
API returns.

Each sync reads every incident the user can see, 200 at a time, and updates rows by
`sys_id`. Records deleted at the
source stay in Lodge.
Nested values are stored as JSON text, and the complete record is kept in
`_lodge_source_json`. A response over 32 MiB or a request over 30 seconds fails
the sync.

## 4. Create incidents

Use **Write to a connected app** with the record type **Incident** and **Create**.

- `summary` becomes the short description.
- `fields` holds any other incident fields, by their ServiceNow names. Include the
  fields your instance requires.

Lodge does not update or close incidents.

If ServiceNow does not confirm a write, Lodge does not send it again. Check ServiceNow
before starting a new one.

## Troubleshooting

**HTTP 401 or 403.**
The token expired, or its user may not read these records. Replace the token or fix
the user's permissions.

References: [Table API](https://www.servicenow.com/docs/r/api-reference/rest-apis/c_TableAPI.html).
