# Recovering detached property indexing

`POST /ontology/tabular/mappings/{mapping_id}/materialize` with `force_rebuild=false`
reuses a successful parent only when its source, mapping and semantic dependency
pins still match. Active index work coalesces. A successful compatible coverage
certificate makes admission a true no-op. Failed or cancelled work resumes its
certified entity selection; a missing certificate or changed parser definition
starts a full-scope child repair. This includes legacy parents whose successful
child indexed only changed entities. The response includes the authoritative
child's status, `replaces_run_id`, and recovery telemetry. The parent does not
rerun or reopen source files. Full repair reads the current accepted entity
bindings in the parent's exact tenant, project, branch, mapping and table scope.

Entity materialization success does not prove typed-property coverage. A native
parent without compatible successful baseline coverage selects all accepted
output entities, plus changed or purged entities requiring reconciliation. Only
a compatible certified source baseline permits a smaller changed-entity selection.
Coverage records bind the source transaction, mapping/schema/semantic inputs,
canonical parser fingerprint and active property names, types, enums and aliases.
Child success validates the fingerprint again and publishes coverage atomically
with graph release. Definition changes during indexing prevent certification;
admission then creates a fresh full selection starting at entity zero.

Each logged entity-ID selection has its own generation. The original child retains
its failure, deadline, attempt counters, telemetry and checkpoint. A same-selection
successor gets a new deadline and retry budget and resumes the certified committed
prefix. Full repair gets a new generation and cursor. Both use normal post-commit
dispatch and lease recovery. Broker failure leaves queued work durable.
Cancellation targets the current child through the existing run cancel endpoint.
Damaged checkpoints, inconsistent scope, uncertified inherited debt or superseded
responsibility fail closed with an operator-readable conflict.

The successful parent terminal transaction publishes its work ledger, child and
graph dependency together. A later parent incorporates unfinished certified work
from prior pending children before superseding their graph responsibility, even
when its own delta has no changed entities. Child success releases the exact graph
dependency once. Minute maintenance reclaims bounded pages after certified child
success, including certified transferred work. Failed work remains retained;
execution history and coverage manifests remain available.

## Deployment and compatibility

Migration 0546 adds the generation-bound ledger, immutable replacement links,
current-child uniqueness, and protocol-specific active status constraints and
recovery indexes. Deploy the migration before API and worker code. Verify the
active API and Azure materialization Job template use the intended release before
admitting work. New active executions use `queued_v2`, `running_v2` and `stalled_v2`.
Older workers cannot claim or reclaim them, including expired leases. New workers
accept legacy active statuses. API reads normalize these statuses to `queued`,
`running` and `stalled`.

The migration refuses a downgrade that would discard selection data, replacement
history or active protocol-v2 work. Complete or cancel work with a compatible
worker and retain the migration when restoring an older application image; older
workers leave protocol-v2 work unclaimed rather than indexing an incomplete set.

Native numeric parser updates are coverage changes. Finite integer, float and
Decimal inputs retain their numeric value, including exponent-form values and
integers beyond binary-float precision; fuzzy extraction from string inputs is
unchanged. Boolean and nonfinite inputs remain unparsed numbers. Raw text and
the trimmed text value remain available. A certificate issued by an older
parser is incompatible even when a particular mapping has no affected values;
its supported child-only recertification reconciles values and publishes the
new certificate without rerunning the source or rewriting equal typed rows.
