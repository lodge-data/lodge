# Retrieval-Governed Ontology Extraction

Web-scale ontology extraction must not pass the project ontology into crawler
prompts. The ontology can grow to thousands of entity types, fields, and
relationships; prompt stuffing makes extraction slow, incomplete, and biased
toward whatever subset happened to fit.

The crawler contract is open-world:

- extract raw entity type, field, and relationship surfaces from the source,
- preserve complete source locator, value, context, nearby labels, and table
  path when present,
- never mint canonical registry vocabulary as a side effect of extraction.

Backend resolution is the governance boundary. The resolver retrieves and ranks
small candidate sets from existing registry rows:

- `entity_type_definitions.name` and `type_aliases`,
- `entity_type_definitions.properties` and property `aliases`,
- `relationship_type_definitions.name` and `predicate_aliases`,
- endpoint type constraints for relationship candidates.

High-confidence matches can materialize as canonical ontology values or graph
relationships. Low-confidence and unmatched observations stay in
`ontology_raw_observations` with their full evidence and cluster key so
operators can promote them later as aliases, new properties, new relationship
types, or ignored noise.

Source watchers are attached only after resolution. A watcher records the source
asset, source locator fingerprint, materialization ancestry, target ontology
field or relationship, freshness state, and last error. Watchers follow existing
connector, web-corpus, and tabular materialization refresh paths; they are not a
standalone arbitrary URL polling system.

## Selected-type document contracts

A document contract that selects specific types supplies only those active
project definitions to extraction. The model uses their exact names and
classification descriptions; it must omit entities outside that scope. A
structured response constrains type and predicate values to the selected names.
The bounded prompt has a separate version and is preserved in teacher traces for
reproduction. Every chunk receives the same definitions. Unbounded extraction
keeps the general prompt and discovery behavior, and every path still resolves
vocabulary and enforces source scope before canonical writes.
