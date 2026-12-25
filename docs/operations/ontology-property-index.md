# Ontology property indexing

Typed property rows are a derived index of the current entity and relationship
properties. They preserve raw text and parsed or normalized values for canonical
properties. DataTable-backed timeline history remains in its source table;
normalized identity buckets and property definitions describe how to read it.

Text equality for values up to 512 UTF-8 bytes uses target-specific scoped
covering B-trees on project, tenant, property name, the complete value, target,
and branch. These are the common categorical-filter paths for entities and
relationships and avoid a heap read for every matching target. Longer values
retain the scoped `md5(value_text)` index and always
recheck the complete text value: a digest match alone never establishes
equality. Long text is preserved without truncation.

The four compact fallback typed indexes omit included target IDs. Branch visibility requires
reading the property row; text equality also rechecks the complete text value.
Removing included columns permits B-tree deduplication for types that support it.
Numeric, date and boolean ordering keys and partial predicates remain unchanged,
as do the separate target/property/branch uniqueness indexes.

Migration 0544 replaces the four filter indexes sequentially with the retry-safe
concurrent replacement helper. For each, it builds and validates the new index
before removing the old index, then renames the replacement.
Interrupted builds and completed retries are handled by the helper. It does not
hold a table-blocking index build inside the application migration transaction.
The digest expression, logical scope and partial predicate remain unchanged, so
old and new API workers use the same index throughout a rolling deployment.

Validate index validity, expression and size after deployment. Compare selective
text equality and membership query plans, including their full-text rechecks;
low-cardinality reads, facets, contains and property ordering have different access
patterns. A lower index size does not imply every query must be faster. Do not drop
scope or foreign-key support indexes from scan counts alone.

Migration 0561 adds the short-value covering index concurrently and lowers the
sidecar's analyze scale factor to 0.1%. On production-sized sidecars, stale
cardinality estimates can otherwise survive hundreds of thousands of changes
and turn a small categorical filter into random reads across the full relation.

Property reads select the current branch's value for each target and property,
falling back to Main only when that branch has no value. A branch override is
chosen before applying the value filter: a Main value cannot satisfy a filter
when the selected branch replaced it. Sibling branches never contribute matches,
ordering values, facets, or picked-entity keys. Inherited Main entities keep their
Main values, while branch-owned entities use their branch values.

Detached property-index runs retain fixed operation counters under
`telemetry.property_operations`. Categories separate existing-row reads, entity
reads, staging-table creation/COPY/drop, upserts, deletions, and the new-value
text/number/parser insert paths. They reuse SQL execution timers, including COPY;
no extra queries or raw values are collected. Category DB seconds are subsets of
the existing index-stage DB time, not additional work to add to that total.
Definition, binding, cancellation and other uncategorized queries remain in the
stage total.

Each category records calls, failed calls, DB calls, DB seconds and successful
statement rows. For upserts, statement rows are PostgreSQL's affected-row count,
so conflicts suppressed by the existing `IS DISTINCT FROM` predicate count zero.
Deletion counts likewise use the existing statement result. Stage-COPY rows count
staged input, not changed typed values. Read and DDL categories do not count rows.

`committed_rows` applies only to inserts, upserts and deletions, and advances after
the existing page commit returns successfully. Failed or rolled-back attempts
still contribute statement work and timings, but do not certify committed rows.
A commit whose acknowledgement is lost cannot be certified by these counters.
Counts accumulate across attempts and may include repeated work; they are not a
unique-value inventory or a replacement for source/output coverage verification.

Existing-entity reconciliation compares numeric values using the same decimal
representation that COPY stores in PostgreSQL `NUMERIC`. An unchanged fractional
value does not create a staging row merely because PostgreSQL returned a Decimal
and the parser returned a float. All parsed columns remain checked, so an
incorrect stored numeric value is still repaired even when its raw text matches.

The new-entity numeric SQL lane accepts only bounded decimal literals whose
results agree with the canonical parser. Exponent notation, leading-dot fractions,
and non-space whitespace use the canonical parser; the SQL and Python lane
predicates must describe the same set. SQL converts through the shortest float
text before storing `NUMERIC`, preserving precision shared with the COPY lane.

Missing typed rows are inserted in bounded property/value order to improve index
locality. True updates keep the existing delta-upsert path. The COPY savepoint,
uniqueness-race fallback and page commit ownership are unchanged; sorting does not
introduce independent shard commits or alter recovery cursors.
