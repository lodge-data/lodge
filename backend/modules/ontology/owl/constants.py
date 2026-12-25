"""Shared constants for OWL import/export."""

from __future__ import annotations

import re

from rdflib import XSD, Namespace, URIRef

# Conflict policies for import.
CONFLICT_SKIP = "skip"
CONFLICT_ERROR = "error"
CONFLICT_POLICIES = frozenset({CONFLICT_SKIP, CONFLICT_ERROR})

# Single-value side cardinalities — the ``.to`` end is constrained
# to at most one, which is what owl:FunctionalProperty asserts.
_FUNCTIONAL_CARDINALITIES = frozenset({"one_to_one", "many_to_one"})

# Map our property types onto XSD primitives. Keep this stable —
# admin UIs round-trip exports through Protégé and back, and a
# silent change here would alter live deployments' registry
# semantics.
_TYPE_TO_XSD: dict[str, URIRef] = {
    "string": XSD.string,
    "number": XSD.decimal,
    "boolean": XSD.boolean,
    "date": XSD.date,
    "url": XSD.anyURI,
    "enum": XSD.string,
}
# Reverse map: enum and string both map to xsd:string on export,
# but xsd:string MUST round-trip back to "string" — choosing
# "enum" without enum_values would land an invalid property.
# enum_values are not preserved across round-trip; widening
# enum→string on import is the safe degradation.
_XSD_TO_TYPE: dict[URIRef, str] = {
    XSD.string: "string",
    XSD.decimal: "number",
    XSD.boolean: "boolean",
    XSD.date: "date",
    XSD.anyURI: "url",
}

# Regex copied from entity_types / relationship_types so an
# imported IRI's local name is checked before it reaches the DB.
_NAME_RE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")

# Custom vocabulary predicates — tenant-independent so that exports
# preserve them when imported into another project or tenant.
_VOCAB_NS = Namespace("https://lodge.local/ontology/vocab/")
_VOCAB_REQUIRED = _VOCAB_NS["required"]
_VOCAB_CARDINALITY = _VOCAB_NS["cardinality"]

__all__ = [
    "CONFLICT_ERROR",
    "CONFLICT_POLICIES",
    "CONFLICT_SKIP",
]
