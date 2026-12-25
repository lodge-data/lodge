"""Small RDF graph read helpers for OWL import."""

from __future__ import annotations

from typing import Optional

from rdflib import OWL, RDFS, Graph, Literal, URIRef


def _first_label(graph: Graph, s: URIRef) -> Optional[str]:
    return _first_string(graph, s, RDFS.label)


def _first_string(graph: Graph, s: URIRef, predicate: URIRef) -> Optional[str]:
    for o in graph.objects(s, predicate):
        if isinstance(o, Literal):
            return str(o)
    return None


def _is_deprecated(graph: Graph, s: URIRef) -> bool:
    for o in graph.objects(s, OWL.deprecated):
        if isinstance(o, Literal) and bool(o.toPython()):
            return True
    return False

__all__ = []
