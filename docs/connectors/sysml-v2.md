# SysML v2 model connector

The SysML v2 connector ingests a systems engineering model as DataTables that
the ontology mapping path consumes like any other table: one row per model
element, one row per relationship between elements, and a table of anything
that could not be read. Every row carries the source it came from, so a
requirement, a part, or a satisfy relationship can be traced back to the model
commit or file it was ingested from.

It reads the standard SysML v2 JSON serialization, either from a Systems
Modeling API server or from an uploaded export. There is no live connection to
any particular repository: you point it at a server you can reach, or hand it a
file.

## 1. Add the connector

Choose exactly one source.

**A SysML v2 API server**

1. `base_url`: the API root, the part before `/projects`, for example
   `https://sysml.example.org/api`. The server must be reachable from Lodge on
   a public address; private and loopback addresses are refused by the egress
   guard that protects every server-side fetch.
2. `project_id`: the project's id on the server.
3. `commit_id`: optional. A specific commit to read. With neither `commit_id`
   nor `branch_id` the connector reads the head of the project's default
   branch. `branch_id` reads that branch's head instead. Setting both is
   rejected.
4. `bearer_token` (credential): optional. Sent as `Authorization: Bearer ...`
   to the server and never to any other host. A `Link` header that points the
   connector at a different host is refused.
5. `page_size`: elements per request (default 1000, at most 10000).

**An uploaded file**

1. Upload the JSON export to the project (Files). Use the array exported by
   the API or the pilot implementation; an object with an `elements` array is
   also accepted.
2. `file_asset_id`: the uploaded file's id. The file must belong to the same
   project as the connector.

## 2. What the tables hold

`elements`, one row per element (primary key `row_key`, which is the commit id
and element id): `element_id` (`@id`), `element_type` (`@type`), `name`
(`declaredName`, else `name`), `short_name`, `qualified_name`, `owner_id`,
`description`, `is_relationship`, `source_locator`, `source_kind` (`api` or
`file`), `project_id`, `commit_id`, and `properties_json`, the element's
complete JSON.

- `qualified_name` is the server's `qualifiedName` when present. Otherwise it is
  derived as `Package::Part::attribute` from the owner chain, with names that
  are not plain identifiers quoted (`'my pkg'::p`). It is empty when any link in
  the chain is unnamed or outside the dataset, rather than guessed.
- `description` is the text of the element's Documentation (from its
  `documentation` references and from Documentation elements it owns). A
  Comment, Documentation, or TextualRepresentation row carries its own `body`.
- Unknown element types are kept and typed by their `@type`.

`relationships`, one row per related pair (primary key `row_key`):
`relationship_id`, `relationship_type` (the element's `@type`),
`relationship_kind`, `relationship_name`, `source_id`, `target_id`, `origin`,
and the same provenance columns.

| `relationship_kind` | Comes from |
|---|---|
| `ownership` | each non-relationship element and its owner (`origin` = `ownership`) |
| `typing` | FeatureTyping |
| `specialization` | Specialization, Subclassification, Conjugation |
| `subsetting`, `redefinition` | Subsetting, ReferenceSubsetting, Redefinition |
| `membership` | OwningMembership, FeatureMembership, and other memberships |
| `satisfy` | SatisfyRequirementUsage (the owner satisfies the requirement unless `satisfyingFeature` is given) |
| `verify` | RequirementVerificationMembership and other verification types |
| `connection` | Connector, ConnectionUsage, flows, successions, bindings, interfaces |
| `allocation`, `dependency` | AllocationUsage, Dependency |
| `other` | any other element that names a `source` and `target` |

Ends come from `source`/`target` when the element has them, otherwise from the
element's role fields (`typedFeature`/`type`, `subclassifier`/`superclassifier`,
`client`/`supplier`, `satisfyingFeature`/`satisfiedRequirement`, and the other
standard pairs), otherwise from `relatedElement` (first is the source). A
relationship element is also present in `elements` with `is_relationship` true.

`parse_issues`, one row per problem (primary key `row_key`): `item_index`,
`severity` (`error` or `warning`), `reason`, `element_id`, `raw_json` (the
whole offending item), `source_locator`, `commit_id`. Errors are items that
could not become an element: not a JSON object, no `@id`, or a repeated `@id`
(the first occurrence is kept). A warning is an element kept despite a defect,
such as a missing `@type`. The table exists only when there is something to
report, and the sync result carries the counts.

## 3. Re-syncing

Rows are keyed on commit and element id, and tables are upserted on that key.
Syncing the same commit again rewrites the same rows. A new commit (or a file
with different content, identified by a content hash in `commit_id`) adds its
own rows beside the earlier ones, so the history of a model stays queryable.
Rows from earlier commits are not removed.

## 4. Map it onto the ontology

Map `elements` with `element_id` as the identity and `name` (or
`qualified_name`) as the name, choosing the entity type from `element_type`
(for example parts, requirements, ports). Map `relationships` with
`source_id` and `target_id` as endpoint identities, using `relationship_kind`
as the relationship type for traceability queries such as which requirements
have no satisfy or verify edge.

## 5. Limits

- The whole model of one commit is read into memory before rows are written.
  A single response page is limited to 128 MiB (lower `page_size` if a server
  reports more) and an uploaded file to 256 MiB; anything larger is refused
  with an error, never read partially.
- Only the standard JSON serialization is read. The textual notation
  (`.sysml`) and the XMI interchange format are not.
- A server that ignores paging parameters and sends no `Link: rel="next"`
  header is read as a single page.
- Derived ends are only as complete as the serialization: a satisfy whose
  `satisfiedRequirement` is not serialized produces no edge.
