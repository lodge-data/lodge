# Salesforce connector

The Salesforce connector reads cases into Lodge and can create new cases. It does
not read other Salesforce objects.

## 1. Get an access token

1. In Salesforce Setup, search for **My Domain** and copy the domain. It ends in
   `.my.salesforce.com`.
2. Choose a user for Lodge. The user needs the **API Enabled** permission, read
   access to cases, and create access if Lodge will open cases.
3. Get an OAuth access token for that user. Salesforce's
   [client credentials flow](https://developer.salesforce.com/blogs/2023/03/using-the-client-credentials-flow-for-easier-api-authentication)
   issues one for the user you name in the app.

Lodge does not refresh this token. Replace it before it expires.

## 2. Add the connector

In Lodge, choose **Add connector** and select **Salesforce**.

| Field | Required | Notes |
|---|---:|---|
| Tenant hostname | Yes | For example `acme.my.salesforce.com`, without `https://`. |
| OAuth bearer token | Yes | The access token from step 1. |

Then choose who may use the connection, review, and connect. See
[account access](account-access.md).

## 3. Sync behavior

Add the connection to a pipeline and run it manually or on a schedule. Cases go into a
table named **Salesforce cases**, keyed by the case `Id`. The columns are the case
number, subject, description, origin, status, priority, and created and last modified
times.

Each sync reads every case the user can see and updates rows by `Id`. Records deleted at the
source stay in Lodge.
Nested values are stored as JSON text, and the complete record is kept in
`_lodge_source_json`. A response over 32 MiB or a request over 30 seconds fails
the sync.

## 4. Create cases

Use **Write to a connected app** with the record type **Case** and **Create**.

- `summary` becomes the case subject.
- `fields` holds any other fields, by their Salesforce API names. Include the
  fields your organization requires.

Lodge does not update or close cases.

If Salesforce does not confirm a write, Lodge does not send it again. Check Salesforce
before starting a new one.

## Troubleshooting

**HTTP 401 or 403.**
The token expired, or its user may not read these records. Replace the token or fix
the user's permissions.

**"Use a tenant hostname ending in .my.salesforce.com."**
Enter the My Domain address, which differs from the address shown while you use
Salesforce in a browser.

References: [Salesforce records in the REST API](https://developer.salesforce.com/docs/platform/api-rest/guide/using-resources-working-with-records.html).
