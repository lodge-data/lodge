# Notion connector

The Notion connector reads pages and database content through Notion's
API and ingests them as documents. It is intended for searchable,
citable project knowledge rather than direct table mirroring.

## Connect

Choose **Notion**, select account access, and click **Sign in with Notion**.
Select the pages Lodge may read on Notion’s consent screen, then return to Lodge
and review. Start date remains an optional source setting. Users do not paste
integration tokens into the connection wizard.

See [account access](account-access.md) for sharing and revocation, and
[provider sign-in apps](oauth-apps.md) for operator registration requirements.
Existing token-backed connections retain their project access until reconnected.

## 3. Sync behavior

Notion emits document records. Synced pages can be chunked, embedded,
cited, and used for ontology extraction when those downstream services
are enabled.

## Troubleshooting

**A page or database is missing.**
Make sure the Notion integration has been explicitly shared with that
page or database. Notion integrations cannot read content they have not
been granted.

**The connector returns an authorization error.**
Reconnect the account and confirm you selected the correct workspace
containing the shared content.

