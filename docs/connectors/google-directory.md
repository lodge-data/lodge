# Google Workspace directory

Import staff accounts as a source table for ontology mappings. This connection
reads staff information. To create mailbox aliases, grant the directory alias action and authorize the admin.directory.user.alias scope.

## Connect

1. Open the project's **Connections → Add connection → Google Workspace directory**.
2. Choose who can use the connection. Allow unattended pipeline use for scheduled refreshes.
3. Sign in with a Google Workspace administrator who can read staff accounts.
   A personal Gmail account cannot read an organization directory.
4. Allow the read-only directory permission, then name and connect the account.
5. Run the first sync and check **Google Workspace users**. Map staff into the
   project's ontology using the stable Google `id`, primary email and aliases in
   `source_json`. Link Lodge identities and configure access rules separately
   after reviewing the mappings.

The Workspace administrator may need to approve Lodge under **Security →
Access and data control → API controls**. Lodge operators maintain the shared
Google app; customers do not create a developer app.

## Lodge operator setup

Use the existing Google OAuth app in **Admin → Integrations → Connector sign-in**.
Enable **Admin SDK API**, add the scope
`https://www.googleapis.com/auth/admin.directory.user.readonly` to the consent
configuration, and register the directory callback alongside existing callbacks:
`https://<public Lodge host>/api/connectors/oauth/google_directory/callback`.

Complete Google's applicable publishing and verification requirements. Configured
credentials alone do not prove Google accepts the callback or permits the
customer's administrator to authorize it. Verify with a real directory sign-in.

## Staff table and refreshes

**Google Workspace users** is keyed by Google `id`. It includes names, primary
email, suspended/archived state and organizational unit. Complete returned fields,
including aliases, organizations, external IDs and manager relations, are retained
in `source_json`. The request excludes unrelated security, address and phone
information. The preview is explicitly limited to five complete staff records;
normal sync reads every page.

Each refresh publishes one complete current snapshot. Renames preserve Google
IDs and Lodge row IDs. Deleted accounts disappear from the current table;
historical transactions remain readable. Suspended and archived accounts remain
explicitly marked. An empty directory is a valid snapshot.

Failed, incomplete, malformed, denied or cancelled reads preserve the last
committed table. Every provider request rechecks tenant, project, owner grant and
background authorization. The same checks run immediately before publication.
Sync uses the standard worker job, progress, cancellation and scheduled pipeline.
Purging the connection removes its source table and stream state through the
standard connector purge path. The next sync reads all staff again.

References: [users.list](https://developers.google.com/workspace/admin/directory/reference/rest/v1/users/list),
[User resource](https://developers.google.com/workspace/admin/directory/reference/rest/v1/users).
