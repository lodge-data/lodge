# QuickBooks Online

QuickBooks is available as a source connector, a pipeline writeback destination,
and a governed object action. Each project binding references an authorized account for
one QuickBooks company. QuickBooks Desktop is not supported by this connector.

## Connect a company

Lodge operators configure the Intuit application once, including the
callback and accounting scope. Customers connect through the provider sign-in
button; they do not enter client credentials. A tenant can also configure its
own Intuit Development/Sandbox app (choosing **Sandbox** when saving its tenant
OAuth client) to connect a free Intuit Developer Sandbox company against
`sandbox-quickbooks.api.intuit.com` without affecting other tenants. Operator
requirements are in [provider sign-in apps](oauth-apps.md).

Add a **QuickBooks Online** connector to the project and authorize the company
in Intuit's consent screen. Lodge encrypts the company binding and tokens.
Source syncs and writeback destinations use the same connection. Refresh-token
rotation is persisted under a database lock, so concurrent readers and writers
do not discard refreshed credentials.

## Read records

Select the record types in the connector settings. The default set is accounts,
vendors, purchases, and bills. Customers, invoices, payments, journal entries,
items, departments, classes, deposits, transfers, credits, sales receipts,
refund receipts, purchase orders, and tax references are also available.

Every sync reads all pages for the selected types and upserts tables by the
QuickBooks record ID. Inactive list records are included. Nested structures,
including complete transaction lines, are preserved as JSON text in table
cells. The source does not infer ontology types or accounting classifications;
map these tables through the project's ordinary mapping tools.

This is a paginated full read, not change-data capture. Missing records are not
deleted from Lodge automatically. A sync observes the provider while it runs;
it is not a transactionally consistent accounting snapshot.

## Pipeline writeback

Add **Write to a connected app**, select the QuickBooks connection, record type, and
**Create** or **Update**. Supply a stable source record key. Connect an upstream
step that produces exactly one accounting record, or bind an explicit `record`
object using normal pipeline input bindings. The record uses the QuickBooks
Accounting API's fields, including its account and vendor references. Lodge
does not guess a bank account, tax treatment, currency conversion, or vendor.

The node queues a write for review by default. Its inspector shows the complete
accounting fields, approval, retry, cancellation, status, and the provider's
returned record. Cancelling prevents a queued write; it cannot reverse an
accounting transaction already accepted by QuickBooks.

Updates require the existing `Id` and the reviewed `SyncToken`. Lodge never
fetches a newer token to force an update over someone else's change. Resolve a
conflict by reviewing fresh provider data and submitting a new approved update.
Use a new record key for that distinct update. Tax codes and tax rates are read
references, not writeback record types.

## Object actions

Choose **Write to a connected app** as an action's execution adapter and pick
the QuickBooks connection, record type, and operation (stored as
`connector_type: "quickbooks"`, `connector_id`, `record_type`, and `operation`);
declare an object input named `record`
in the action's parameter schema. The normal action approval policy applies.
Execution is worker-backed with persisted progress and cancellation checks
before sending. The action's resulting state and graph effects apply only
after QuickBooks confirms the write.

An optional `output_mapping` maps declared, optional action parameters to the
provider's `Id` or `SyncToken`. For example, `{"posted_record_id": "Id"}` makes
the confirmed ID available to the action's ordinary property effects. These
output parameters must not be supplied by callers. Project authors choose
property names and state transitions; shared connector code contains no
receipt- or customer-specific fields.

## Retry and audit

A durable receipt stores the complete requested record and successful provider
response. Failed deliveries retain the full provider diagnostics. Create keys
remain stable across workflow runs, connector deletion, and reconnection to
the same company. Reusing a key with different accounting data fails explicitly.
A retry after an uncertain network response uses the same Intuit request ID.
Object-action create keys use the target object's identity; update keys also
include its reviewed provider version. Pipeline keys are supplied explicitly.

Provider confirmation is separate from local graph updates. If QuickBooks
accepted a write but a Lodge effect failed, the operation records that fact and
the provider response; a subsequent action can reuse the durable receipt.
Inspect the confirmed record before initiating a different write.

## Account access

The shared [connection walkthrough](account-access.md) separates who can use the
account from the accounting actions it may perform. New connections are private
and read-only. Select each required create/update action before connecting, and
allow unattended use explicitly for unapproved scheduled deliveries. Provider
consent alone does not bypass Lodge's action grants or workflow approvals.

## Errors and support

Lodge records Intuit's `intuit_tid` response header with the HTTP status and
connection identifiers in server logs. Failed sync jobs retain the complete
provider response encrypted in `result_details.quickbooks_error.diagnostics_encrypted`;
failed write receipts retain it in `last_failure`. Response IDs and HTTP statuses
remain readable without exposing the complete response to job metadata readers.
An authorized operator can decrypt the diagnostic record with Lodge's existing
`decrypt_credentials` helper and the deployment encryption key. Write receipts
remain subject to the project's existing access controls. Request credentials and accounting request bodies
are not added to server response logs. Share only the relevant diagnostic
record with support, after reviewing it for customer information.

Invalid queries and validation faults stop automatic sync retries until the
request is corrected. Rate limits honor `Retry-After`; server failures use the
normal connector retry policy. Unsupported features, insufficient feature
permissions, and inactive subscriptions stop the affected sync with guidance
to review QuickBooks subscriptions, permissions, or selected record types.
Existing Lodge tables are preserved. Retrying checks QuickBooks again, so a
restored permission or upgraded plan can make the same feature available.
Lodge does not silently drop unavailable fields from approved writes.

Customers can choose **Contact support** from the user menu. An organization's
configured support email takes precedence; otherwise the link uses Lodge's
published contact address, `mark@joinlodge.com`.
