# Enrichment checkpoint contract

Use these semantic sections when creating or auditing durable enrichment state.
Adapt physical field names and storage primitives to the project; do not create
a parallel schema when compatible canonical assets already exist.

## Canonical target

- Stable target identifier
- Display name and aliases
- Input-row or source locator
- Known identity anchors
- Link to the canonical ontology entity

Exactly one canonical target may own a stable identifier.

## Search attempt

- Target identifier
- Exact query or lookup performed
- Retrieval method and timestamp
- Candidate URLs or explicit no-result outcome
- Whether each candidate was opened
- Accepted, rejected, duplicate, inaccessible, or unresolved disposition
- Rejection or ambiguity reason

Preserve the search trail for both successful and sparse cases. Providers and
query shapes are observations, not required constants.

## Raw evidence

- Stable evidence identifier
- Complete URL or source locator
- Source title, publisher, author, and publication date when available
- Retrieval timestamp and extraction method
- Complete captured evidence or durable pointer to it
- Target identity anchors visible in the source
- Access limitations or source reliability notes

Store complete evidence before deriving previews or summaries. A search snippet
alone is not accepted evidence unless the underlying source is genuinely
unavailable and the limitation is recorded.

## Normalized fact

- Stable fact or signal identifier
- Target identifier
- Concrete statement or field/value
- Relevant date, category, organization, or measurement
- Supporting evidence identifiers
- Identity confidence and fact confidence
- Contradiction or supersession status

Facts must remain traceable to opened evidence. Do not turn an inference into a
verified fact; label it as an inference or unresolved hypothesis.

## Relationship

- Stable source and target entity identifiers
- Relationship type inferred from the project's ontology
- Supporting evidence identifiers
- Confidence and temporal bounds when relevant

Reuse canonical entities. Do not create a second person, organization, product,
or place merely to attach enrichment.

## Research case

- Target identifier and canonical entity link
- Status: in progress, terminal verified, terminal sparse/no-find, or needs
  review
- Accepted evidence and fact identifiers
- Search-attempt identifiers
- Rejected candidates and unresolved ambiguity
- Plain-language conclusion and confidence
- Started, updated, and terminal timestamps
- Method or skill version when available

There must be exactly one authoritative case per canonical target. Historical
or superseded cases may remain for audit only when they are explicitly linked
and cannot be mistaken for active duplicates.

## Resume and audit queries

Derive work queues semantically:

- incomplete = canonical targets without an authoritative terminal case;
- needs review = terminal cases with unresolved identity or contradiction;
- complete = terminal verified or terminal sparse/no-find with a durable trail.

Do not classify completion from a recently added field alone. Final audit must
compare distinct canonical stable IDs, authoritative cases, accepted facts,
relationships, and evidence links, and must surface—not silently repair—any
cardinality mismatch that could destroy substantive research.
