# Lodge for Zapier

Lodge is a governed ontology and operational apps platform for manufacturers
and distributors. This Zapier integration connects a person's Lodge account to
Zapier so Zaps can react to Lodge records and write them back.

| Kind | Name | Lodge API |
| --- | --- | --- |
| Trigger | New Record | `GET /api/ontology/entities/page`, `order_by=created_at:desc` |
| Trigger | Updated Record | `GET /api/ontology/entities/page`, `order_by=updated_at:desc` |
| Action | Create Record | `POST /api/ontology/entities` |
| Action | Update Record | `PATCH /api/ontology/entities/{entity_id}/profile` |
| Search | Find Record (with Find or Create Record) | `GET /api/ontology/entities/page` with `search` or `prop` |

Hidden triggers fill the dropdowns: projects (`GET /api/auth/me/projects`),
record types (`GET /api/projects/{project_id}/ontology/effective`) and records
(`GET /api/ontology/entities/page`, summary view). The connection test calls
`GET /api/auth/me`.

## Behavior

- **Records.** Every record output carries `id`, `entity_id`, `project_id`,
  `entity_type`, `name`, `aliases`, `context_summary`, `mention_count`,
  `created_at`, `updated_at`, the nested `properties` object, and each
  property again as a top-level `property_<name>` field. Object and list values are JSON strings in the
  top-level copy.
- **New Record** polls the 100 newest records of the project, optionally of
  one type. Its `id` is the entity id.
- **Updated Record** polls the 100 most recently updated records. Its `id` is
  `<entity_id>:<updated_at>`, so each change triggers once, including a change
  that puts back an earlier value, and a record seen again unchanged does not
  trigger.
- **Create Record** shows one field per property the record type declares,
  plus Other Properties for any other declared name. Lodge refuses a second
  record of the same type with the same name (ignoring case and spacing), and the
  error names the existing record.
- **Update Record** changes the name, summary, aliases or properties. With
  Replace Existing Values on (the default), properties whose new value differs
  from the stored one are sent in `corrects`, which Lodge requires before it
  replaces a value. Turned off, Lodge refuses such an update.
- **History-kept properties.** A property the type marks `temporal` is sent as
  a dated value starting at Effective Date. The integration refuses to send
  one without an Effective Date.
- **Find Record** needs a record type and a name, a property value, or both.
  Name matches are exact, ignoring case and spacing, which is the rule Lodge
  uses to refuse duplicates, so Find or Create Record never creates a record
  Lodge would refuse. When more than 1,000 records contain the searched name
  and none of them matches exactly, the search fails and asks for a property
  filter instead of reporting that nothing was found.
- **Errors.** A 401 from Lodge asks Zapier to refresh the access token. Other
  errors show Lodge's `detail` (or the OAuth `error_description`), including
  each field of a validation error.

## Authentication

OAuth 2.1 against Lodge's authorization server at `https://lodgeplatform.com`
(discovery: `/.well-known/oauth-authorization-server`):

- Authorization code grant with PKCE S256 (`enablePkce: true`).
- Scopes `read:projects read:entities write:entities`.
- The client authenticates with `client_secret_post`.
- Access tokens last one hour, and Zapier refreshes them automatically. Lodge
  rotates the refresh token on every refresh, and a refresh token used twice
  revokes the connection.

On Lodge's consent page the person approves the connection for their whole
organization or for one project. A one-project connection lists only that
project. Scopes never widen what the person's own project role allows.

## Run the tests

Node 22 or later.

```sh
cd integrations/zapier
npm install
npx jest
npx zapier-platform validate
```

The tests use `nock` and make no network calls.

## Publish the integration

The Zapier account owner runs these steps once.

1. Register the integration with Zapier and note its numeric app id, shown by
   `npx zapier-platform integrations` or in the Zapier developer dashboard:

   ```sh
   cd integrations/zapier
   npx zapier-platform login
   npx zapier-platform register "Lodge"
   ```

2. Register Zapier as an OAuth client of Lodge, replacing `<ID>` with the app
   id from step 1:

   ```sh
   curl -sS https://lodgeplatform.com/api/oauth/register \
     -H 'content-type: application/json' \
     -d '{
       "client_name": "Zapier",
       "redirect_uris": ["https://zapier.com/dashboard/auth/oauth/return/App<ID>CLIAPI/"],
       "grant_types": ["authorization_code", "refresh_token"],
       "response_types": ["code"],
       "token_endpoint_auth_method": "client_secret_post"
     }'
   ```

   The response contains `client_id` and `client_secret`. Lodge shows the
   secret only once, so store it in the team password manager.

3. Give the integration its client credentials and push it:

   ```sh
   npx zapier-platform push
   npx zapier-platform env:set 1.0.0 CLIENT_ID=<client_id> CLIENT_SECRET=<client_secret>
   ```

   `env:set` applies to the version given. Set it again for each new version.

4. In the Zapier editor, connect a Lodge account and run each trigger, action
   and search once against a test project before inviting users or
   submitting the integration for the App Directory.
