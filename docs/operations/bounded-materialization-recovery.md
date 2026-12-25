# Bounded materialization recovery

## Retained checkpoint recovery

Use retained-output recovery only when an interrupted timeline materialization
has a complete committed preparation and entity checkpoint, an earlier completed
timeline cache publication, and unchanged source, mapping, schema, and relationship
inputs. Matching hashes alone do not certify the current outputs.

The operator entry points are `enqueue_bounded_recovery` and
`resume_bounded_recovery` in
`backend/modules/ontology/tabular_mapping/bounded_recovery_plan.py`. Run them in
the mapping's tenant and project-branch context. Commit admission before offering
the returned run ID through the normal materialization worker dispatcher. The
worker owns the lease, progress, cancellation, phase commits, and final transition.
Do not call the recovery engine inline from an HTTP request.

Initial admission requires explicit checkpoint, completed cache publication, and
previous-definition mapping IDs, plus maximum entity and property-index change
counts. It refuses active mappings with an active run, incomplete checkpoints,
changed timeline value definitions, and a fresh admission after an interrupted
recovery. Only timeline shadow definitions may differ from the retained cache.

Published recovery plans retain their named preparation and scratch generations
past the ordinary terminal-run retention window. Failed or cancelled recovery
attempts keep that evidence for a later bounded resume. Reclamation resumes when
the recovery completes or a newer materialization in the same mapping and exact
scope completes. Other generations remain reclaimable. This retention does not
restore already reclaimed rows or make a checkpoint a completion certificate;
the worker still rejects missing or invalidated evidence.

Recovery verifies entity values, identifier claims, relationship provenance, and
reverse output coverage. It compiles direct relationship observations from one
bounded immutable-source read. It can widen only source-proven missing date ranges,
with at most 1,000 repairs and durable before/after images. It never changes source
records, rewrites entity facts, replays materialization, or rebuilds timeline arrays.
Extra, missing, changed, or unsupported outputs fail verification instead of being
silently accepted.

Typed-index recovery reduces an oversized batch before writing, then checkpoints
only the successfully processed prefix. The next batch reuses that smaller size.
The limits remain 128 entities, 20,000 existing or desired values, and 2,000 changes
per batch, plus the saved whole-job change budget. Ownership failures, exhausted
whole-job budgets, and an individual record that cannot fit remain failures.
Cancelled or failed indexing resumes independently of its completed materialization.

The source read defaults to at most 4 million decoded rows, 32 files, 768 MiB of
object downloads, and 120 seconds. Its temporary graph uses a reserved bounded
SQLite scratch area. Source objects up to 64 MiB use one authenticated download
within that existing reservation and are deleted after reading. Larger objects
use the bounded range reader. Both paths retain cancellation and storage accounting.
These budgets are saved with the graph phase and cannot be
replaced on retry. A limit failure remains a failed recovery, not a completion
certificate.

Cache reuse certificates identify the exact source reference, identity, source
revision, cache revision, and equivalent value definitions. They preserve existing
cache arrays and matrices. The worker verifies the complete published cache and
rechecks retained output revisions before committing a recovery baseline. The
verification metadata identifies the retained checkpoint and records
`retained_output_recovery`; the interrupted predecessor stays failed or cancelled.

Cache metadata verification uses pages of 128 sources and constrains both sides
of each cache/source join to that page. This prevents whole-source join sorts
from turning a reuse check into repeated large scans. This phase does not read
source files or rebuild missing arrays; missing or stale caches fail verification.

The normal detached property-index worker checks every retained entity under the
saved whole-job write budget. Automatic materialization stays held until that
current child completes and publishes matching coverage and graph-refresh handoff.
A completed graph parent alone does not release the hold. Typed index rows from
a merged branch belong to Main before compaction; recovery resolves their owner
using the property-value table and current membership in the same transaction.
Rows from an active foreign branch remain outside the allowed repair scope.

For an interrupted graph recovery, resume only the latest terminal attempt with
`resume_bounded_recovery`. The successor copies the saved budgets, proofs and
interval before-images, then revalidates them. It cannot reset the budget or accept
changed inputs. If the graph phase completed, the successor avoids repeating the
initial output traversal: after cache verification, it reconstructs the bounded
source graph and validates every saved output page once against both source
values and current revisions. It also rechecks missing targets and their exact
retained ledger entries. Incomplete phases retain the original repair path;
completed phases never perform additional repairs. Neither path skips a page
using an old progress cursor. For a completed parent with interrupted indexing, use the index
worker's retry path; do not enqueue another graph recovery. Use the ordinary
materialization cancellation request while a recovery worker is active.

Mappings without a retained checkpoint are ineligible for this path. For
entity-only timeline mappings with existing outputs, use source verification
below. Initial materialization is separate work requiring its own operator scope
and budget.

## Recovery after verified scratch was reclaimed

A failed retained-output recovery whose entity and graph phases both completed
can explicitly select `resume_bounded_recovery(..., reconstruct_verified=True)`.
This is eligible only with contiguous original entity page proofs, complete graph
coverage, fully committed interval repairs, unchanged inputs, and the original
source, repair, and property-index budgets. It cannot adopt an incomplete
verification or a mapping that has never produced outputs.

The worker reads the bounded immutable source once to recover identity order and
relationship observations. For each entity page it reconstructs a candidate from
current contributions and scalar values, then requires the exact original digest
of payloads, binding revisions, identifier claims, and compilation contract.
Candidate values are never trusted merely because a mapping or source hash
matches. A changed page fails recovery rather than recalculating or rewriting it.

Normal entity, claim, provenance, timeline-reference, graph, missing-target, and
reverse-coverage checks still run. Relationship intervals must already match the
complete source; this path adds no repairs. Original repair before-images remain
intact. Temporary page revision witnesses share the existing graph scratch
reservation. The disposable graph stores relationship types as bounded integer
ordinals into the validated definition, preserving the original type names for
matching and unresolved-target checks. This avoids repeating type strings for
every source pair without increasing the scratch cap. After cache verification, the worker rechecks witnesses and coverage
before publishing completion, recording `authenticated_source_verification` with
the fresh source audit, counts, and revision digest. The normal detached index
worker must still complete before automatic refresh is released.

## Source-verified timeline recovery

`enqueue_timeline_recovery` and `resume_timeline_recovery` in
`backend/modules/ontology/tabular_mapping/timeline_recovery_plan.py` support
entity-only timeline mappings whose retained preparation was reclaimed. Use the
same tenant/branch context, admission commit, worker dispatcher, cancellation,
and index-completion requirements as retained checkpoint recovery.

Admission requires a stopped latest attempt, unchanged committed inputs, existing
normalized source references, and explicit entity, missing-matrix, cell, and
property-index change budgets. It records the exact missing matrix identities;
the worker cannot insert matrices outside that set or overwrite existing ones.
The maximum scope is 4,000 identities, 1,024 timeline properties, 128 million
repair cells, and 2 million index changes. Native scalar verification also caps
the identity/property product at 2 million.

The worker reads the logical source snapshot, including position deletes and the
mapping filter, with limits of 1,024 files, 4 million decoded rows, 768 MiB of
downloads, and 120 seconds. It derives the normal scalar projections and ordered
timeline evidence in bounded scratch storage.
Source-read storage operations share bounded metering reservations, with exact
usage settled when verification finishes or fails. Encrypted download threads
retain the caller's tenant, metering reservation, and deadline context. Resource
limits and per-operation admission remain enforced.

Scalar verification requires 384 MiB of admitted incremental memory, including
its 128 MiB native-engine limit, and checks incremental process usage throughout
the pass. It uses the existing per-job and shared-worker headroom calculation;
it does not increase worker capacity or change concurrency.

It checks current entity facts, identifier claims, contribution provenance,
all existing cache representations,
and exact reverse coverage. A source hash or an old completion flag alone cannot
certify any output.

Only a missing packed matrix may be inserted, using property arrays already
verified against the complete source. Existing arrays, matrices, facts, claims,
and contributions stay unchanged. Each repair and its cumulative budget commit
together. Before publishing completion, the worker rechecks row revisions and
complete coverage within a final transaction with a 120-second deadline. Revision
reads cover at most 32 source bindings per page and read shared property
definitions once per page. Before comparing any cache values, the worker locks
its source and a scoped entity/mapping cache generation. Database statement
triggers advance this generation for inserts, updates, deletes, and truncation,
including old and new cache owners and normalized/legacy reference owners.
Bulk writes increment each affected owner once per statement. Other mappings'
cache changes do not invalidate the proof. Generation records contain only
mutation metadata; creating one does not certify any existing values.

The worker retains each generation and its row version only for this attempt.
The final transaction reacquires shared generation locks in pages of at most
32 owners and requires both versions to match. Deleted or replaced generation
records, changed cache values, and added or removed cache rows fail verification.
A second generation check before publication also detects the worker's own
transactional cache writes. Shared locks remain held through publication; a
committed checkpoint cannot stand in for a held final lock.

All cache mutation triggers must be enabled for replica writes too and have
the exact installed bodies. Trigger and function revisions reject schema changes
between phases, including disable/re-enable. A table lock compatible with ordinary
cache writers prevents trigger/table DDL during proof reads. Cache value reads
may omit individual cache row locks only while their scoped generation lock is
held in the same transaction. Matrix, reference, source, entity, definition,
contribution, ownership, and claim fences remain required. Cascading deletion
can remove a null-header cache row after its owning reference disappears; the
required source/reference fence rejects that deletion independently of the
generation counter.

The metadata fence still checks scoped reference membership and all non-cache
row versions. Current normalized-cache counts must match captured coverage;
legacy caches must cover every current scoped reference, backed by the unique
reference constraint and guarded cache generation. Source value evidence is
released from scratch only after its identity has been verified; identity coverage
and audit counts remain. The SQLite generation/count records share the existing
256 MiB cap. Matching generations alone never establish a completion certificate.
The 120-second deadline, per-binding bounds, ownership witnesses, complete source
and value comparisons, and shared locks remain mandatory. A changed output,
unsupported shape, exceeded limit, or interruption fails closed.

Resume keeps the original repair identities and cumulative budget, then repeats
source and output verification. It does not reuse a previous attempt's transient
row-version proof. Successful publication records `source_verified_output_recovery`
and queues full current-entity indexing under the original index budget. Recovery
bookkeeping is excluded from semantic input hashes; mapping and source inputs
remain part of the certificate. Historical failed or cancelled runs remain intact.

Timeline value comparisons use temporary typed row digests. Numeric lanes use
big-endian doubles and a separate null bitmap, preserving signed zero and
infinities while keeping nulls distinct. Type order is part of the digest.
Stored values still require exact cache types and reject numeric NaNs; source
values follow the cache writer's normalization. Non-numeric values retain JSON
string and boolean encoding. The spool is recreated for each attempt, so these
digests neither replace persisted cache definition fingerprints nor change
materialization hashes. Recovery budgets and output-verification gates are
unchanged.


Revision-fence performance verification must retain real PostgreSQL row locks
and representative per-source property counts. A warm, read-only query sample
can identify a query cost but cannot establish the final transaction's runtime
or concurrency safety. Compare complete ordered digests, test updates from an
independent committed connection, and check per-source bounds and reference
membership changes. Production diagnostic reads remain bounded and read-only;
only the deployed worker's successful final fence certifies the outputs.
