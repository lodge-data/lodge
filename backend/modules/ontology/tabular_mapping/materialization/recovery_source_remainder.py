"""Prove unmatched source pairs have no current target, without obsolete ledgers."""

from sqlmodel import col, select

from backend.core.ontology.branch_visibility import owned_by_clause
from backend.models.tables.tabular_ontology import EntityTabularContribution as Contribution
from backend.modules.ontology.tabular_mapping.materialization.recovery_graph_source import (
    _definition,
)
from backend.modules.ontology.tabular_mapping.materialization.recovery_graph_verification import (
    _require_inactive_dependencies,
)
from backend.modules.ontology.tabular_mapping.materialization.recovery_source_inputs import (
    require_source_recovery_inputs,
)


def verify_current_source_remainder(
    session, *, mapping, table, pins, graph, source_proof, validation, resolved, check_cancel
):
    """Certify only current target absence under the mapping's explicit skip policy.

    All existing edges must first match complete source pairs, provenance and
    independently verified source entity bindings. Final revision, dependency
    and reverse-coverage fences remain required before baseline publication.
    """

    def inputs():
        require_source_recovery_inputs(
            session, mapping=mapping, table=table, pins=pins, check_cancel=check_cancel
        )
        _require_inactive_dependencies(session, mapping, pins)

    inputs()
    _definition(mapping, validation, resolved)
    source_proof.verify_source_coverage(pins["prepared_rows"])
    counts = graph.counts()
    if counts["matched"] != source_proof.relationships:
        raise ValueError("Matched source graph differs from verified relationship coverage")
    by_type = {item.relationship["relationship_type"]: item.target_mapping for item in resolved}
    unresolved = 0
    for page in graph.remaining():
        inputs()
        for kind in {row["kind"] for row in page}:
            target = by_type[kind]
            found = session.exec(
                select(Contribution.id)
                .where(
                    Contribution.mapping_id == target.id,
                    Contribution.datatable_id == target.datatable_id,
                    Contribution.project_id == mapping.project_id,
                    Contribution.tenant_id == mapping.tenant_id,
                    owned_by_clause(Contribution, mapping.project_branch_id),
                    col(Contribution.row_key).in_(
                        {row["target"] for row in page if row["kind"] == kind}
                    ),
                    col(Contribution.entity_id).is_not(None),
                    col(Contribution.relationship_id).is_(None),
                )
                .limit(1)
            ).first()
            if found is not None:
                raise ValueError(
                    "Source relationship is missing although its current target exists"
                )
        unresolved += len(page)
    if unresolved != counts["unmatched"]:
        raise ValueError("Source target-absence traversal has incomplete coverage")
    inputs()
    return dict(
        entities=source_proof.entities,
        relationships=source_proof.relationships,
        unresolved=unresolved,
    )
