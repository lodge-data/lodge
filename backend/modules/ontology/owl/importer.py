"""OWL/RDF import for a project ontology registry."""

from __future__ import annotations

import uuid
from typing import Optional

from rdflib import OWL, RDF, RDFS, Graph, Literal, URIRef
from sqlmodel import Session

from backend.modules.ontology.entity_types import (
    DuplicateNameError,
    InvalidPropertyError,
    create_type_definition,
    deprecate_type_definition,
)
from backend.modules.ontology.owl.constants import (
    _NAME_RE,
    _VOCAB_CARDINALITY,
    _VOCAB_REQUIRED,
    _XSD_TO_TYPE,
    CONFLICT_ERROR,
    CONFLICT_POLICIES,
    CONFLICT_SKIP,
)
from backend.modules.ontology.owl.helpers import _first_label, _first_string, _is_deprecated
from backend.modules.ontology.owl.namespace import _local_name_from_iri
from backend.modules.ontology.owl.types import ImportReport, UnknownConflictPolicyError
from backend.modules.ontology.relationship_types import (
    UnknownCardinalityError,
    UnknownEntityTypeError,
    create_relationship_type,
    deprecate_relationship_type,
)


def parse_graph(
    session: Session,
    *,
    tenant_id: Optional[uuid.UUID],
    project_id: uuid.UUID,
    graph: Graph,
    conflict_policy: str = CONFLICT_SKIP,
    created_by: Optional[uuid.UUID] = None,
    acknowledge_dependents: bool = False,
) -> ImportReport:
    """Walk an RDF graph and create entity + relationship type
    definitions in the project registry.

    Conflict policy:
      - ``skip`` (default): existing names preserved; collisions
        are reported in ``ImportReport.types_skipped`` /
        ``relationships_skipped``.
      - ``error``: first collision raises :class:`DuplicateNameError`
        from the underlying service. The session is NOT auto-rolled
        back — callers run inside their own transaction and decide
        whether to abort.

    Bad rows (invalid local names, unknown XSD types) accumulate
    in ``ImportReport.warnings``. We deliberately don't raise on
    them: a foreign OWL export will inevitably contain shapes we
    can't represent, and the import should land what it can.
    Destructive merges (rename, overwrite) are out of scope here.

    A class marked ``owl:deprecated`` is imported deprecated. When relationship
    types or mappings of other projects already name that type, the import
    raises :class:`TypeDependentsError` listing them unless
    ``acknowledge_dependents`` is set, as deprecating the type directly does.
    """
    if conflict_policy not in CONFLICT_POLICIES:
        raise UnknownConflictPolicyError(
            f"conflict_policy {conflict_policy!r} must be one of {sorted(CONFLICT_POLICIES)!r}"
        )

    report = ImportReport()
    # Vocab predicates live in a tenant-independent namespace
    # so round-trips across tenants preserve required +
    # cardinality.
    custom_required = _VOCAB_REQUIRED
    custom_cardinality = _VOCAB_CARDINALITY

    # First pass: collect classes + their properties so a single
    # create call carries the full property list (the type registry
    # service validates the whole list at once).
    classes: dict[str, dict] = {}
    for s, _, _ in graph.triples((None, RDF.type, OWL.Class)):
        if not isinstance(s, URIRef):
            continue
        local = _local_name_from_iri(s, "types")
        if local is None or "/" in local:
            # Not minted by us, or it's a property IRI we'll
            # walk in the next pass.
            continue
        if not _NAME_RE.match(local):
            report.warnings.append(f"skipping class with invalid local name: {local!r}")
            continue
        classes[local] = {
            "iri": s,
            "display_name": _first_label(graph, s) or local,
            "description": _first_string(graph, s, RDFS.comment),
            "deprecated": _is_deprecated(graph, s),
            "properties": [],
        }

    # Second pass: every owl:DatatypeProperty whose domain is a
    # class we picked up.
    for prop_iri, _, _ in graph.triples((None, RDF.type, OWL.DatatypeProperty)):
        if not isinstance(prop_iri, URIRef):
            continue
        local = _local_name_from_iri(prop_iri, "properties")
        if local is None or "/" in local:
            # ``None`` → not in our namespace; slash → nested
            # segments after /properties/ (a malformed or
            # foreign IRI we deliberately don't try to interpret).
            continue
        # Property IRI shape: types/<class>/properties/<prop>
        # Walk its domain to find the owning class.
        domain = next(graph.objects(prop_iri, RDFS.domain), None)
        if not isinstance(domain, URIRef):
            report.warnings.append(f"skipping property without rdfs:domain: {prop_iri!s}")
            continue
        class_local = _local_name_from_iri(domain, "types")
        if class_local is None or class_local not in classes:
            report.warnings.append(f"skipping property with unrecognized domain: {prop_iri!s}")
            continue
        if not _NAME_RE.match(local):
            report.warnings.append(f"skipping property with invalid local name: {local!r}")
            continue
        prop_range = next(graph.objects(prop_iri, RDFS.range), None)
        prop_type = _XSD_TO_TYPE.get(prop_range) if isinstance(prop_range, URIRef) else None
        if prop_type is None:
            report.warnings.append(
                f"skipping property {local!r} of unsupported range {prop_range!s}"
            )
            continue
        # An OWL datatype property carries no notion of time; it imports as one
        # value per record, and the type editor can make it time-varying later.
        prop_dict: dict = {"name": local, "type": prop_type, "temporal": False}
        prop_desc = _first_string(graph, prop_iri, RDFS.comment)
        if prop_desc:
            prop_dict["description"] = prop_desc
        # Custom required marker; default false.
        required = next(graph.objects(prop_iri, custom_required), None)
        if isinstance(required, Literal) and bool(required.toPython()):
            prop_dict["required"] = True
        classes[class_local]["properties"].append(prop_dict)

    # Now create / skip each class.
    for name, payload in sorted(classes.items()):
        try:
            row = create_type_definition(
                session,
                tenant_id=tenant_id,
                project_id=project_id,
                name=name,
                display_name=payload["display_name"],
                description=payload["description"],
                properties=payload["properties"],
                created_by=created_by,
            )
            report.types_created.append(name)
            # Re-apply deprecation if the source graph carried
            # owl:deprecated. Without this, a round-trip
            # export → import → export would silently drop
            # deprecation flags — a real correctness hole given
            # that deprecated types still carry attribution for
            # live entities tagged with them.
            if payload["deprecated"]:
                deprecate_type_definition(
                    session, row.id, acknowledge_dependents=acknowledge_dependents
                )
        except DuplicateNameError:
            if conflict_policy == CONFLICT_ERROR:
                raise
            report.types_skipped.append(name)
        except InvalidPropertyError as exc:
            report.warnings.append(f"could not create class {name!r}: {exc}")

    # Relationships pass — done after classes because
    # create_relationship_type validates that from/to types exist
    # in the registry (or are the wildcard "*"). If we did rels
    # first, every from/to would 422.
    for s, _, _ in graph.triples((None, RDF.type, OWL.ObjectProperty)):
        if not isinstance(s, URIRef):
            continue
        local = _local_name_from_iri(s, "relationships")
        if local is None or "/" in local:
            continue
        if not _NAME_RE.match(local):
            report.warnings.append(f"skipping relationship with invalid local name: {local!r}")
            continue
        domain = next(graph.objects(s, RDFS.domain), None)
        rng = next(graph.objects(s, RDFS.range), None)
        from_type = "*"
        to_type = "*"
        if isinstance(domain, URIRef):
            inferred = _local_name_from_iri(domain, "types")
            if inferred is not None and "/" not in inferred:
                from_type = inferred
        if isinstance(rng, URIRef):
            inferred = _local_name_from_iri(rng, "types")
            if inferred is not None and "/" not in inferred:
                to_type = inferred
        # Cardinality from custom predicate; default many_to_many
        # if the export came from a foreign OWL graph that didn't
        # mint our predicate.
        card_lit = next(graph.objects(s, custom_cardinality), None)
        cardinality = str(card_lit) if isinstance(card_lit, Literal) else "many_to_many"
        try:
            rel_row = create_relationship_type(
                session,
                tenant_id=tenant_id,
                project_id=project_id,
                name=local,
                display_name=_first_label(graph, s) or local,
                description=_first_string(graph, s, RDFS.comment),
                from_entity_type=from_type,
                to_entity_type=to_type,
                cardinality=cardinality,
                created_by=created_by,
            )
            report.relationships_created.append(local)
            if _is_deprecated(graph, s):
                deprecate_relationship_type(session, rel_row.id)
        except DuplicateNameError:
            if conflict_policy == CONFLICT_ERROR:
                raise
            report.relationships_skipped.append(local)
        except (UnknownEntityTypeError, UnknownCardinalityError) as exc:
            report.warnings.append(f"could not create relationship {local!r}: {exc}")

    return report


__all__ = ["parse_graph"]
