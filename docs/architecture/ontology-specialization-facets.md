# Ontology Specialization Facets

Lodge represents broad entities and their facets as separate graph entities joined by
one generic relationship type: `specialization_of`.

Direction is always specialized entity to broader entity.

The entity-type `parent_type` DAG describes class inheritance and constrains identity
comparability. It does not constrain instance-level facet direction: valid
specializations may cross rigid type families, such as a facility facet of an
organization or a sports team facet of a university. Cross-type endpoints must both
be registered world types.

Examples:

- `Michigan football` `specialization_of` `University of Michigan`
- `University of California, Berkeley` `specialization_of` `University of California`
- `Elite 11 Austin Regional` `specialization_of` `Elite 11`

This edge is not an identity merge. Accepting a specialization decision must keep both
entity IDs, protect the identity pair from merging, and write the relationship through
the graph-fact proposal path.

## Resolution Outcomes

M3 review packages use these outcomes:

- `same_entity`: accept the identity merge.
- `distinct`: protect against an identity merge when the evidence proves unrelated
  non-identity.
- `specialization_of`: protect against an identity merge and propose a
  `specialization_of` graph fact.
- `insufficient_context`: make no mutation.

Parent/subunit pairs are not binary hard negatives. They are specialization candidates
when directional evidence is present, and insufficient context when the evidence is too
sparse.

## Graph Contract

`specialization_of` is the only relationship type in this lane. Domain-specific aliases
such as `team_of`, `campus_of`, or `department_of` are not accepted.

Specialization writes must:

- seed the project-scoped `specialization_of` relationship type once,
- validate that both endpoints belong to the project and tenant,
- require cross-type endpoints to be active registered world types,
- reject self-edges and cycles,
- create a protected identity reject for the pair,
- upsert a graph-fact relationship proposal,
- accept the relationship only through guarded graph-fact acceptance.

Entity pages expose accepted inbound specialization descendants as a facet map. The
facet map groups children by `specialization_kind` when present, otherwise by entity
type. Every facet remains a separately addressable entity.

## Multi-Outcome Ingestion

M3 and review-package adjudication artifacts must enter Lodge through the
multi-outcome ingestion bridge, not through raw database writes or a parallel
training-only path.

Use `training/m3/review/apply_multi_outcome_adjudication.py` for artifact-backed imports. It
accepts row-level decisions, packet-level decisions, concrete packet pair rows, and
specialization relationship plans. The bridge converts them into the existing Lodge
mutation boundaries:

- `same_entity` row decisions become bounded identity accept actions.
- `distinct` row or packet decisions become protected identity reject actions.
- `specialization_of` becomes a protected identity reject plus a graph-fact
  `specialization_of` proposal.
- `insufficient_context` is non-mutating.

Packet-level `same_entity` decisions are intentionally deferred by this bridge until a
component merge planner can choose a safe minimal accept sequence. The importer must
not blindly accept every pair represented by a packet because earlier accepts can retire
entities and invalidate later pair decisions.
