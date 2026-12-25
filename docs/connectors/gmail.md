# Gmail connector

The Gmail connector reads mailbox content through the Gmail API. It
writes one document per thread, carrying the readable message bodies, and
one **Gmail messages** table with a row per message for structured
questions such as who emailed whom and when. Sync reads mail. Approved
actions can send through the same login when sending is enabled.

## Connect

Choose **Gmail**, select who may use the account, and click **Sign in with Gmail**.
Read access is included. Select **Send email** only when this account should also
send messages. Google requests the send permission only when selected. After
sign-in, choose labels by name and optionally enter a Gmail search, then review.
An empty label selection includes all labels allowed by the search.

To change permissions after setup, open the Gmail connection and select
**Manage permissions**. Use **Who can use it** to share with selected projects.
Enable **Let pipelines use it unattended** if pipelines owned by other people
should use the shared login, then save. To add sending, select **Send email**
and **Save and reconnect Gmail**, then grant the requested permissions in Google.

A login with **Send email** can also be your personal sending account: under
**Email sending** in the account menu choose **Gmail** and pick the login. Mail
you approve then goes out as that mailbox, with no App Password. See
[email delivery](../email-delivery.md).

Tokens stay encrypted on the account. Shared project bindings reference that
account rather than copying credentials. See [account access](account-access.md)
for sharing, organization policy, unattended use, and disconnecting.

Lodge operators configure the Google application and enable the Gmail API once.
Organization-owned applications remain an administrative option under
[provider sign-in apps](oauth-apps.md).

## Sync behavior

During sync, Lodge pages through every thread that matches the search
query and labels, and reads labels for connection checks and preview
context. It fetches each full thread with `format=full`, decodes
readable `text/plain` bodies, uses the stripped `text/html` rendering
(with link targets kept) when it carries more text than the plain part or
plain text is unavailable, and stores a plain-text transcript with the
message headers and body content. Alert and digest senders often put the
content only in the HTML part.

When Google's per-user quota is exceeded partway through a large
mailbox, the sync waits out the quota window and continues instead of
failing.

A sync skips threads with no new messages. To re-ingest every thread
(for example after an ingestion improvement), start a run of a pipeline that
syncs the connection with `reprocess_all_documents: true` in the run request
(`POST /api/admin/pipelines/definitions/{definition_id}/runs`). Downstream, the document pipeline can
chunk, embed, cite, and extract entities from synced email text when
those project services are enabled.

## Gmail messages table

Every sync upserts one row per message, keyed by `message_id`, into the
**Gmail messages** table. Rows are written in batches as threads are read,
so a large mailbox never has to fit in memory. Messages removed from Gmail
stay in the table.

| Column | Type | Contents |
| --- | --- | --- |
| `message_id` | text | Gmail message ID (primary key) |
| `thread_id` | text | Gmail thread ID |
| `internal_date` | text | When Gmail received the message, as a UTC ISO 8601 timestamp |
| `from_email` | text | Sender address, lowercase |
| `from_name` | text | Sender display name |
| `to_emails` | text | JSON array of lowercase `To` addresses |
| `cc_emails` | text | JSON array of lowercase `Cc` addresses |
| `subject` | text | Subject line |
| `label_ids` | text | JSON array of Gmail label IDs |
| `is_sent` | boolean | True when the message carries the `SENT` label |
| `snippet` | text | Gmail's short preview of the message |
| `permalink` | text | `https://mail.google.com/mail/u/0/#all/<thread_id>` |

The table holds only Gmail's snippet, never message bodies. Read the full
text in the thread document. The permalink opens the thread in the first
Google account signed in to the browser (`u/0`).

Editable settings:

- **Sync scope**: choose `mailbox` (default) to sync matching threads
  across the mailbox, or `outbox_threads` to sync only verified inbound
  replies for emails sent from this project's outbox and tracked threads
  (preventing unrelated mailbox threads and unreplied outbound messages
  from entering the project Library).
- **Search query**: optional Gmail search syntax such as
  `newer_than:30d`, `label:inbox`, or `from:alice@example.com`.
- **Label IDs**: optional Gmail label IDs such as `INBOX`, `SENT`,
  `CATEGORY_PERSONAL`, or `Label_123`.
- **Include Spam and Trash**: includes those folders when listing
  threads.
- **Thread limit**: optional cap on threads read per sync. Leave it
  empty, the default, to read every matching thread. When set, the
  preview warns how many matching threads the cap leaves out.

## Troubleshooting

**The connector shows `auth_revoked`.**
The token expired, was revoked, or no longer carries `gmail.readonly`.
Re-authorize the connector.

**The connector says the Gmail API is disabled.**
Enable **Gmail API** in the same Google Cloud project as the OAuth
client. The error message includes the exact project and activation URL
when Google returns them.

**Google shows `redirect_uri_mismatch`.**
The authorized redirect URI in Google Cloud must exactly match the URL
Lodge sends: `https://YOUR-LODGE-HOST/api/connectors/oauth/gmail/callback`.
Set `LODGE_CONNECTOR_OAUTH_BASE_URL` if Google is seeing an internal
host, `http`, or a non-public port.

**Messages are missing.**
Verify the Google account, OAuth scopes, and any mailbox filters in the
connector configuration.
