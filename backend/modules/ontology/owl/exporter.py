"""OWL/RDF export for a project ontology registry."""

from __future__ import annotations

import logging
import uuid
from typing import Optional

from rdflib import OWL, RDF, RDFS, XSD, Graph, Literal, Namespace
from sqlmodel import Session

from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.relationship_type_definitions import RelationshipTypeDefinition
from backend.modules.ontology.entity_types import list_type_definitions
from backend.modules.ontology.owl.constants import (
    _FUNCTIONAL_CARDINALITIES,
    _TYPE_TO_XSD,
    _VOCAB_CARDINALITY,
    _VOCAB_REQUIRED,
)
from backend.modules.ontology.owl.namespace import (
    _entity_iri,
    _property_iri,
    _relationship_iri,
    tenant_namespace,
)
from backend.modules.ontology.relationship_types import list_relationship_types

logger = logging.getLogger(__name__)


def build_graph(
    session: Session,
    *,
    tenant_id: Optional[uuid.UUID],
    project_id: uuid.UUID,
    include_deprecated: bool = True,
) -> Graph:
    """Serialize the project's ontology registry to an RDF graph.

    ``include_deprecated`` defaults to ``True`` for export — a
    deprecated type still carries attribution in the live data
    (entities tagged with it persist), so the export must surface
    it tagged with ``owl:deprecated`` rather than silently
    dropping it. An admin UI that wants only-active types can pass
    ``False``.
    """
    ns = tenant_namespace(tenant_id)
    g = Graph()
    g.bind("lodge", ns)
    g.bind("owl", OWL)
    g.bind("rdfs", RDFS)
    g.bind("xsd", XSD)

    types = list_type_definitions(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        include_deprecated=include_deprecated,
    )
    for t in types:
        _emit_entity_type(g, ns, t)

    rels = list_relationship_types(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        include_deprecated=include_deprecated,
    )
    for r in rels:
        _emit_relationship_type(g, ns, r)

    return g


def _emit_entity_type(g: Graph, ns: Namespace, t: EntityTypeDefinition) -> None:
    iri = _entity_iri(ns, t.name)
    g.add((iri, RDF.type, OWL.Class))
    g.add((iri, RDFS.label, Literal(t.display_name)))
    if t.description:
        g.add((iri, RDFS.comment, Literal(t.description)))
    if t.deprecated_at is not None:
        g.add((iri, OWL.deprecated, Literal(True)))
    for prop in t.properties or []:
        prop_name = prop.get("name")
        prop_type = prop.get("type")
        if not isinstance(prop_name, str) or prop_type not in _TYPE_TO_XSD:
            # Defensive: validate_properties caught this on write,
            # but JSONB drift can land malformed rows. Skip — the
            # alternative (raising in the export path) would lock
            # an entire admin export behind an editorial fix.
            logger.warning(
                "skipping malformed property on type %s/%s: %r",
                t.tenant_id,
                t.name,
                prop,
            )
            continue
        prop_iri = _property_iri(ns, t.name, prop_name)
        g.add((prop_iri, RDF.type, OWL.DatatypeProperty))
        g.add((prop_iri, RDFS.domain, iri))
        g.add((prop_iri, RDFS.range, _TYPE_TO_XSD[prop_type]))
        description = prop.get("description")
        if isinstance(description, str) and description:
            g.add((prop_iri, RDFS.comment, Literal(description)))
        if prop.get("required") is True:
            # owl:minCardinality 1 in OWL2-DL would be a Restriction
            # blank-node hanging off the class. To keep the export
            # readable we annotate the property directly with a
            # custom predicate; round-trip preserves it.
            g.add((prop_iri, _VOCAB_REQUIRED, Literal(True)))


def _emit_relationship_type(g: Graph, ns: Namespace, r: RelationshipTypeDefinition) -> None:
    iri = _relationship_iri(ns, r.name)
    g.add((iri, RDF.type, OWL.ObjectProperty))
    g.add((iri, RDFS.label, Literal(r.display_name)))
    if r.description:
        g.add((iri, RDFS.comment, Literal(r.description)))
    if r.deprecated_at is not None:
        g.add((iri, OWL.deprecated, Literal(True)))
    if r.from_entity_type != "*":
        g.add((iri, RDFS.domain, _entity_iri(ns, r.from_entity_type)))
    # ``*`` → no rdfs:domain — semantically "any class", which is
    # what OWL means when the predicate is omitted.
    if r.to_entity_type != "*":
        g.add((iri, RDFS.range, _entity_iri(ns, r.to_entity_type)))
    if r.cardinality in _FUNCTIONAL_CARDINALITIES:
        g.add((iri, RDF.type, OWL.FunctionalProperty))
    # Cardinality lives behind a custom predicate so import can
    # round-trip it precisely. Standard OWL would express
    # "many_to_many" via two restrictions on each end class — too
    # noisy for a readable export.
    g.add((iri, _VOCAB_CARDINALITY, Literal(r.cardinality)))

__all__ = ["build_graph"]
