"""IRI namespace helpers for OWL import/export."""

from __future__ import annotations

import uuid
from typing import Optional

from rdflib import Namespace, URIRef


def tenant_namespace(tenant_id: Optional[uuid.UUID]) -> Namespace:
    """Stable IRI namespace for ontology exports.

    Project scope controls the exported definitions; the tenant segment
    keeps IRIs disambiguated for shared triple stores.
    """
    suffix = f"{tenant_id}/" if tenant_id is not None else "platform/"
    return Namespace(f"https://lodge.local/ontology/{suffix}")


def _entity_iri(ns: Namespace, name: str) -> URIRef:
    return ns[f"types/{name}"]


def _relationship_iri(ns: Namespace, name: str) -> URIRef:
    return ns[f"relationships/{name}"]


def _property_iri(ns: Namespace, type_name: str, prop_name: str) -> URIRef:
    return ns[f"types/{type_name}/properties/{prop_name}"]


_NAMESPACE_PREFIX = "https://lodge.local/ontology/"


def _local_name_from_iri(iri: URIRef, prefix: str) -> Optional[str]:
    """Pull the trailing path segment off an IRI we minted.

    Returns ``None`` for IRIs that don't match our namespace
    shape. The caller treats that as "ignore, not part of our
    model" — a foreign IRI from OBO Foundry / schema.org / etc.
    must not produce a name that lands in our DB.

    Defends against IRI smuggling: an attacker-supplied IRI like
    ``https://attacker.example/ontology/types/evil/types/injected``
    would otherwise have ``rfind("/types/")`` return the LAST
    occurrence and yield ``"injected"``. The prefix guard rejects
    any IRI that doesn't start with the Lodge namespace before
    we touch ``rfind`` at all.
    """
    iri_str = str(iri)
    if not iri_str.startswith(_NAMESPACE_PREFIX):
        return None
    marker = f"/{prefix}/"
    idx = iri_str.rfind(marker)
    if idx < 0:
        return None
    tail = iri_str[idx + len(marker) :]
    # ``types/person`` shape — no nested slash for the entity-type
    # case; ``types/person/properties/email`` for properties.
    return tail

__all__ = ["tenant_namespace"]
