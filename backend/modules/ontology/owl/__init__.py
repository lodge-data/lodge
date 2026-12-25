"""OWL / RDF import + export for a project ontology registry.

Researchers operating in institutional settings already have OWL
ontologies (NCBO BioPortal, OBO Foundry, internal Protégé files).
This module bridges those into Lodge's project registry — and
exports back out so the curated ontology can be cited / shared /
opened in Protégé / loaded into a triple store.

Mapping (Lodge ↔ OWL):

  EntityTypeDefinition.name           → owl:Class IRI
  EntityTypeDefinition.display_name   → rdfs:label
  EntityTypeDefinition.description    → rdfs:comment
  EntityTypeDefinition.deprecated_at  → owl:deprecated "true"^^xsd:boolean
  property in .properties             → owl:DatatypeProperty with
                                         rdfs:domain on the class

  RelationshipTypeDefinition.name     → owl:ObjectProperty IRI
  .display_name                       → rdfs:label
  .description                        → rdfs:comment
  .from_entity_type                   → rdfs:domain (or rdfs:Resource
                                         if "*")
  .to_entity_type                     → rdfs:range
  .cardinality                        → owl:FunctionalProperty
                                         iff one_to_one|many_to_one
                                         (single value at .to side)
  .deprecated_at                      → owl:deprecated "true"

Property data types map to XSD primitives:
  string  → xsd:string
  number  → xsd:decimal
  boolean → xsd:boolean
  date    → xsd:date
  url     → xsd:anyURI
  enum    → xsd:string  (enum_values not preserved on round-trip;
                         OWL has no idiomatic enum-of-strings —
                         these could be modeled as owl:oneOf
                         restrictions if researchers start asking
                         for it)

IRI namespace: exported ontology IRIs live under
``https://lodge.local/ontology/<tenant_id>/`` for tenant isolation,
and the selected project controls which definitions are included.
NULL-tenant exports use ``platform/`` in place of the UUID so they
cannot collide with real tenant/project namespaces in a shared
triple store.

Round-trip guarantee: export → parse → import (skip-on-conflict)
is a no-op for an unchanged registry. The reverse (import a
foreign OWL → export) preserves names, labels, comments, and
property domains; it does NOT preserve OWL-specific axioms we
have no native column for (subClassOf chains, equivalentClass,
disjoint, restrictions other than rdfs:domain).
"""

from __future__ import annotations

from backend.modules.ontology.owl.constants import (
    CONFLICT_ERROR,
    CONFLICT_POLICIES,
    CONFLICT_SKIP,
)
from backend.modules.ontology.owl.exporter import build_graph
from backend.modules.ontology.owl.importer import parse_graph
from backend.modules.ontology.owl.namespace import tenant_namespace
from backend.modules.ontology.owl.types import (
    ImportReport,
    OwlImportError,
    UnknownConflictPolicyError,
)

__all__ = [
    "CONFLICT_ERROR",
    "CONFLICT_POLICIES",
    "CONFLICT_SKIP",
    "ImportReport",
    "OwlImportError",
    "UnknownConflictPolicyError",
    "build_graph",
    "parse_graph",
    "tenant_namespace",
]
