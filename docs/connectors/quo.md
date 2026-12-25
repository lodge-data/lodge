# Quo

The Quo connector reads contacts, phone numbers, users, conversations, messages,
calls, and tasks into project tables. Each sync rereads and upserts the records
visible to the API key. Existing rows that disappear from Quo remain in Lodge;
purging the connection removes its connector-owned assets and sync state.

## Connect

1. In Quo, sign in as a workspace owner or admin. Open workspace settings, then
   **API**, and generate an API key for Lodge. Quo keys grant full API access.
2. In Lodge, add a **Quo** connection and enter the key. Choose who may use the connection, then review and connect.
3. Add the connection to a pipeline and run it manually or on a schedule.
   Enable **Include call transcripts and summaries** to read them with calls;
   Quo requires a Business or Scale plan for these endpoints.

Quo lists messages and calls by conversation. Its message API accepts up to ten
E.164 participants; its call API accepts one E.164 participant. Conversations
with other participant formats or unsupported group sizes remain in the
conversations table, but their message or call history cannot be retrieved by
these endpoints. A sync warning reports how many conversations were skipped.
Quo's list APIs apply the workspace owner's access scope by default. Recordings are not included. A failed or cancelled sync can be run
again; keyed rows already saved are updated on replay.

See [Quo API authentication](https://www.quo.com/docs/api-reference/authentication)
and [rate limits](https://www.quo.com/docs/api-reference/rate-limits).

## Write to Quo

Use **Write to a connected app** in a reviewed action or pipeline to send a text,
create or update a contact or task, or mark a conversation open, done, or read.
Grant the specific write actions to the connection. Texts use your Quo number
and Quo's messaging charges and registration requirements apply.

Contact updates require the last updated time that was reviewed; task updates
require the reviewed revision. Lodge rereads the record and preserves contact
fields omitted from the change, including custom fields. Quo does not provide
an atomic version precondition, so an edit made between that read and the update
can still be overwritten.

Quo does not document an idempotency key for writes. If a request's result is
uncertain after a timeout or interruption, Lodge does not automatically send it
again. Check Quo before submitting a new reviewed write.
