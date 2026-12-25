"""Authenticate reconstructed entity inputs against previously verified page evidence."""

import json

from sqlmodel import col, select

from backend.core.ontology.branch_visibility import owned_by_clause
from backend.models.knowledge.entities import Entity
from backend.models.tables.tabular_ontology import EntityTabularContribution as Contribution
from backend.modules.ontology.tabular_mapping.materialization.keys import _row_key
from backend.modules.ontology.tabular_mapping.materialization.recovery_checkpoint import (
    RetainedBindingPage,
)
from backend.modules.ontology.tabular_mapping.materialization.recovery_claims import (
    verify_current_claim_bindings,
)
from backend.modules.ontology.tabular_mapping.materialization.recovery_source_inputs import (
    require_source_recovery_inputs,
)
from backend.modules.ontology.tabular_mapping.materialization.recovery_verification import (
    _proof,
    entity_proof_context,
)
from backend.modules.ontology.tabular_mapping.materialization.time_series_shadow_store import (
    PREPARED_TIME_SERIES_SHADOWS,
)


def authenticate_saved_entity_page(
    session,
    *,
    mapping,
    table,
    pins,
    source_order,
    saved,
    validation,
    projection_envelope,
    check_cancel,
):
    """Return candidate source inputs only when the original full page hash matches.

    The worker supplies ordered identities from a complete immutable source read
    and a page from the persisted, complete historical verification. Entity
    values are candidates, never independent source evidence: their exact payload,
    binding revisions, current claims and compilation contract must reproduce the
    original proof. Normal value/provenance verification, reverse coverage,
    graph/cache/index checks and final revision fences are still required.
    """
    if (
        not 0 < len(source_order) <= 128
        or type(saved.get("start")) is not int
        or saved["start"] < 0
        or saved.get("count") != len(source_order)
        or [ordinal for ordinal, _ in source_order]
        != list(range(saved["start"], saved["start"] + len(source_order)))
        or len({key for _, key in source_order}) != len(source_order)
    ):
        raise ValueError("Saved entity proof differs from the bounded source order")
    owner = require_source_recovery_inputs(
        session, mapping=mapping, table=table, pins=pins, check_cancel=check_cancel
    )
    pairs = session.exec(
        select(Contribution, Entity)
        .join(Entity, Entity.id == Contribution.entity_id)
        .where(
            Contribution.mapping_id == mapping.id,
            Contribution.datatable_id == table.id,
            Contribution.project_id == mapping.project_id,
            Contribution.tenant_id == mapping.tenant_id,
            owned_by_clause(Contribution, owner),
            col(Contribution.row_key).in_([key for _, key in source_order]),
            Entity.project_id == mapping.project_id,
            Entity.tenant_id == mapping.tenant_id,
            owned_by_clause(Entity, owner),
        )
        .limit(129)
        .with_for_update(read=True)
        .execution_options(populate_existing=True)
    ).all()
    by_key = {contribution.row_key: (contribution, entity) for contribution, entity in pairs}
    if len(pairs) != len(source_order) or set(by_key) != {key for _, key in source_order}:
        raise ValueError("Saved entity proof has missing or duplicate current bindings")
    rows, evidence = [], []
    for ordinal, key in source_order:
        check_cancel()
        contribution, entity = by_key[key]
        if (
            contribution.source_transaction_id != table.live_transaction_id
            or contribution.relationship_id is not None
            or contribution.relationship_key is not None
            or contribution.error is not None
            or _row_key(table.id, contribution.identity_values) != key
            or PREPARED_TIME_SERIES_SHADOWS in contribution.source_columns
        ):
            raise ValueError("Saved entity proof has a changed source binding")
        shadows = {
            prop["property"]: entity.properties[prop["property"]]
            for prop in validation.time_series_properties
            if entity.properties.get(prop["property"]) is not None
        }
        payload = {**contribution.source_columns, PREPARED_TIME_SERIES_SHADOWS: shadows}
        if len(json.dumps(payload, default=str, allow_nan=False).encode()) > 256 * 1024:
            raise ValueError("Saved entity payload exceeds its bounded proof page")
        rows.append(
            dict(
                ordinal=ordinal,
                entity_id=entity.id,
                contribution_id=contribution.id,
                entity_revision=entity.updated_at,
                contribution_revision=contribution.updated_at,
                row_key=key,
                identity_filter=contribution.identity_values,
                identity_values=contribution.identity_values,
                payload=payload,
            )
        )
        evidence.append(
            dict(
                identity_values=contribution.identity_values,
                representative=contribution.source_columns,
                shadows=shadows,
            )
        )
    claims = verify_current_claim_bindings(
        session,
        rows=rows,
        mapping=mapping,
        table=table,
        projection_envelope=projection_envelope,
        check_cancel=check_cancel,
    )
    page = RetainedBindingPage(tuple(rows), saved["start"] + len(rows), False)
    if (
        _proof(
            page,
            claims,
            start=saved["start"],
            contract=entity_proof_context(projection_envelope, validation),
        )
        != saved
    ):
        raise ValueError("Current values do not reproduce the previously verified entity page")
    return evidence


def require_authenticated_history(plan):
    """Accept only complete historical verification, preserving all original budgets."""
    from dataclasses import asdict
    from uuid import UUID

    from backend.modules.ontology.tabular_mapping.materialization.interval_recovery import (
        _restore_verified_plan,
    )
    from backend.modules.ontology.tabular_mapping.materialization.recovery_source import (
        RecoveryReadLimit,
    )

    entities = plan.get("entity_verification", {})
    graph = plan.get("graph_verification", {})
    if (
        plan.get("version") != 1
        or plan.get("kind") not in {None, "authenticated_source"}
        or entities.get("version") != 1
        or entities.get("complete") is not True
        or graph.get("version") != 1
        or graph.get("complete") is not True
        or graph.get("source", {}).get("complete") is not True
        or plan.get("graph_budget") != {"source": asdict(RecoveryReadLimit()), "max_repairs": 1000}
        or not isinstance(entities.get("pages"), list)
        or not entities["pages"]
        or type(plan.get("prepared_rows")) is not int
        or not 0 < plan["prepared_rows"] <= 200_000
    ):
        raise ValueError("Authenticated reconstruction requires complete original bounded proofs")
    ordinal = claims = 0
    for page in entities["pages"]:
        count = min(128, plan["prepared_rows"] - ordinal)
        if (
            not isinstance(page, dict)
            or page.get("start") != ordinal
            or type(page.get("count")) is not int
            or page["count"] != count
            or count <= 0
            or type(page.get("claims")) is not int
            or page["claims"] < 0
            or not isinstance(page.get("digest"), str)
            or len(page["digest"]) != 64
            or any(character not in "0123456789abcdef" for character in page["digest"])
        ):
            raise ValueError("Authenticated entity history has incomplete or invalid pages")
        ordinal += count
        claims += page["claims"]
    if (
        ordinal != plan["prepared_rows"]
        or entities.get("entities") != ordinal
        or entities.get("claims") != claims
        or graph.get("entities") != ordinal
        or any(
            type(graph.get(key)) is not int or graph[key] < 0
            for key in ("relationships", "unresolved")
        )
    ):
        raise ValueError("Authenticated history has inconsistent verified coverage")
    repairs = plan.get("interval_repair")
    if repairs is not None:
        original = _restore_verified_plan(
            repairs, [], plan["mapping_fingerprint"], UUID(plan["source_transaction_id"])
        )
        if set(repairs["backups"]) != {str(change.relationship_id) for change in original}:
            raise ValueError("Authenticated history has unfinished or extra interval repairs")
    return {"entities": ordinal, "claims": claims}
