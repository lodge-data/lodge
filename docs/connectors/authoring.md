# Connector authoring

Start from [`backend/core/connectors/templates/minimal_http_connector.py`](../../backend/core/connectors/templates/minimal_http_connector.py) for a small JSON API. Register the concrete source in `SourceRegistry`, import it from the sources package, and add a connector guide to the [connector index](README.md). Choose the existing document, file, or table ingestion path that matches the provider's data.

## Auth and Config

Define the provider identity and a `ConfigSpec` with validated configuration and credential schemas. Make resource scope explicit in configuration, such as a workspace, account, bucket, or query. A registered connector needs editable configuration or a useful `preview_sync` so an operator can verify what it will read. Keep credentials separate from ordinary configuration and mark secret schema fields with `SECRET_MARKER`.

## Guided Setup

Write setup for someone who has never opened the provider's admin pages. Give the spec a `setup_guide` (`console_url`, `console_label`, and ordered `steps`): the connection window shows it beside the form as a numbered checklist with a link that opens the provider. Each step names where to click, what to copy, and which Lodge field it goes in. Give every field a description that says what it looks like and where to find it, and raise `ValueError` messages that say how to fix the problem. Prefer provider sign-in to pasted keys wherever the provider supports it.

When the provider must be told about Lodge after the connection exists (a callback or reply URL), implement `connection_setup(connector)` and, where the provider's API allows it, `apply_connection_setup(connector, key, value)`. An item may carry `input` (`{"secret", "placeholder"}`) when only the user can supply the value, such as a key the provider shows once. The window then shows a masked field and passes what was pasted as `value` (never logged or audited), and items without `input` receive `value=None`. The window then ends on **Finish setting up** with a **Set it up for me** button, and the Connections page keeps a **Finish setup** link. Implement `check_project_eligibility(session, project)` when an organization must be enabled first; the window explains it before the user fills anything in, and creation refuses with the same message. A source whose provider always pushes events sets `ALWAYS_RECEIVES_WEBHOOKS = True` instead of relying on a per-connection `webhook_enabled` switch.

## Changing a Connection Later

People must be able to change what a connection reads without deleting it. Declare every
such choice in `config_schema`, and the Connections page offers it in the change dialog with
no extra code. A setting that says where the key is sent, or who it signs in as, goes in
`_KEY_DESTINATION` in `backend/core/connectors/security/owner_changes.py` instead.
`test_connector_fixed_settings.py` fails for a new type that skips either step.

## Sync Behavior

Declare streams and stable provider keys. Bound each run, paginate through provider responses, respect rate limits, and report an upstream refusal as an error rather than an empty success. Show progress during long syncs and check cancellation at page, record, and external-call boundaries. Do not replace a table to implement an ordinary incremental sync.

## Downstream Writes

Use the shared ingestion and DataTable write paths so assets retain connector provenance and project scope. Document ingestion can publish `document.chunks.materialized` after chunks are durable. Connector completion can call `dispatch_pipeline_triggers_for_connector_completion` through the worker's sync-completion path after the source writes are committed. Test the resulting assets and lineage, not only the provider fetch.

## Writing Back to the Provider

A two-way connector registers a writer in [`backend/core/connectors/writers`](../../backend/core/connectors/writers/__init__.py) and adds one import line to `_load_writers`. Nothing else in the execution paths changes: the **Write to a connected app** object action (`connector_write` adapter) and pipeline step reach every provider through that registry, the connector catalog lists the writer's record types in `write_record_types`, and connection grants offer `<connector_type>.<record_type>.<operation>` actions.

A writer declares `record_types` (name, a plain-language `label`, operations, the provider fields a confirmed write returns, and optionally `fields`) and implements four methods. `fields` (`WriteField`: name, description, the operations it applies to and is required for, and whether it is one value, a list, or name/value pairs) lets an object action fill the record from its inputs with `{{input}}`, which is how an automation writes a record built from the object it fired on. Leave it empty when the record is one free-form object. `validate` rejects a record the provider would refuse, before anything is reserved. `receipt_key` turns the caller's keys into the replay identity: `target_key` names the Lodge record and `request_key` this one request (action run, pipeline delivery, notification). Key an append-style create (a message, a comment, an appended row) on `request_key` so each request writes once, an entity-style create on `target_key` so one Lodge record is one provider record, and an update on the record plus the version or reviewed content it was checked against so a later reviewed update is a new write. `account_identity` names the remote account so receipts never cross accounts. `write` performs the provider write using `request_id` as the provider's idempotency key when it has one (reads it needs first, such as a lookup or a precondition check, come before), calls `context.before_write` immediately before each request that changes provider data, and raises `ConnectorWriteError` with the provider's full response and support references. Never retry inside `write`; the receipt path retries with the same request id. A rate-limited response becomes a `ConnectorWriteError` with `retry_after_seconds` in its provider details. `writers/connection.py` loads the connection and its grant-checked secrets for an action, and `writers/http.py` sends one request to a fixed provider origin and builds the error with the full response. See the QuickBooks writer for an entity-style example and the Slack, Asana, and Google Sheets writers for field-based, append-style, and precondition-checked writes.

## Incremental Updates

Choose an explicit state model: external listings compare provider IDs and stored assets on every run, while internal streams persist a cursor or checkpoint. Commit a cursor only after its records are durable. Replaying the same page must be idempotent; a cancelled or failed run must leave the last complete state readable. Define how an operator backfills older data in the connector guide.

## Purge Behavior

State which connector-owned assets and sync state are removed by `POST /api/connectors/{connector_id}/purge-data`. Keep purge scoped to that connector and project; never delete unrelated assets merely because they share a provider account or table. Cover repeated purge and partial failures in tests.

## Secrets Handling

Read credentials through the encrypted connector credential path. Never write tokens, authorization headers, signed URLs, or provider responses containing secrets to logs, progress messages, or asset metadata. Test redaction of failures returned to operators.

## Tenant and Project Isolation

Every lookup, write, cursor, preview, and purge must use the authorized tenant and project context. Provider identifiers alone are not authorization keys. Add focused tests with another tenant or project using the same provider ID to prove isolation.

## Local Testing

Run focused unit tests for schema validation, pagination, retries, rate limits, cursor replay, cancellation, and error classification. Run an integration test that persists the output asset and exercises connector lineage and downstream triggers. Run the relevant connector contract slice, the backend lint and type checks, and the focused checks from `scripts/agent-test-plan.py --base origin/main` before opening a PR.
