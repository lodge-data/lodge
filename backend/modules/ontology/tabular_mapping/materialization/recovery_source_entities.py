"""Verify current entity outputs against bounded, freshly derived source pages."""

import json

from sqlmodel import col, select

from backend.core.ontology.branch_visibility import owned_by_clause
from backend.models.tables.tabular_ontology import EntityTabularContribution as Contribution
from backend.modules.ontology.tabular_mapping.materialization.recovery_claims import (
    verify_current_claim_bindings,
)
from backend.modules.ontology.tabular_mapping.materialization.recovery_entities import (
    verify_bound_entity_rows,
)
from backend.modules.ontology.tabular_mapping.materialization.recovery_source_binding import (
    bind_source_evidence_page,
)


def verify_source_entity_page(
    session, *, mapping, table, pins, page, validation, projection_envelope, check_cancel
):
    """Read and verify values, provenance and claims; the worker owns final fences.

    Only the already-consumed immutable source may supply this page. Returned
    bindings need global uniqueness/coverage and revision verification before
    baseline publication. Existing entity, contribution and claim rows are never
    rewritten, including resolution-archived physical members.
    """
    rows = bind_source_evidence_page(
        session, mapping=mapping, table=table, pins=pins, page=page, check_cancel=check_cancel
    )
    config = mapping.mapping_config
    if (
        validation.row_filter
        or sorted(validation.identity_columns) != sorted(config.get("identity_columns", []))
        or validation.time_series_properties != config.get("time_series_properties", [])
    ):
        raise ValueError("Entity validation differs from complete source evidence")
    projections = verify_bound_entity_rows(
        session,
        rows=rows,
        identity_field="identity_values",
        mapping=mapping,
        table=table,
        validation=validation,
        projection_envelope=projection_envelope,
        check_cancel=check_cancel,
    )
    contributions = session.exec(
        select(Contribution)
        .where(
            col(Contribution.id).in_([row["contribution_id"] for row in rows]),
            Contribution.mapping_id == mapping.id,
            Contribution.project_id == mapping.project_id,
            Contribution.tenant_id == mapping.tenant_id,
            owned_by_clause(Contribution, mapping.project_branch_id),
        )
        .with_for_update(read=True)
        .execution_options(populate_existing=True)
    ).all()
    if len(contributions) != len(rows):
        raise ValueError("Source contribution coverage changed during value verification")
    for contribution in contributions:
        check_cancel()
        expected = {
            key: value
            for key, value in projections[contribution.entity_id].items()
            if key not in {"projection_run_id", "source_materialization_id"}
        }
        actual = {key: getattr(contribution, key) for key in expected}
        if json.dumps(actual, sort_keys=True, default=str, allow_nan=False) != json.dumps(
            expected, sort_keys=True, default=str, allow_nan=False
        ):
            raise ValueError("Source contribution projection differs from compiled output")
    claims = verify_current_claim_bindings(
        session,
        rows=rows,
        mapping=mapping,
        table=table,
        projection_envelope=projection_envelope,
        check_cancel=check_cancel,
    )
    return rows, claims
