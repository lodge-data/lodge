"""Leased, resumable verification of retained entity and identifier outputs."""

import hashlib
import json
from copy import deepcopy

from sqlalchemy import text

from backend.modules.ontology.projection.materialization_run_cancellation import (
    BOUNDED_RECOVERY_OPTION,
)
from backend.modules.ontology.tabular_mapping.materialization.recovery_checkpoint import (
    read_retained_binding_page,
)
from backend.modules.ontology.tabular_mapping.materialization.recovery_claims import (
    verify_retained_claim_page,
)
from backend.modules.ontology.tabular_mapping.materialization.recovery_entities import (
    verify_retained_entity_page,
)


def verify_retained_outputs(
    session,
    *,
    run,
    mapping,
    table,
    validation,
    projection_envelope,
    check_cancel,
    phase_checkpoint,
    progress_callback,
    page_size=128,
):
    """Persist page proofs through the ordinary worker's fenced checkpoints.

    Resume rechecks bindings, claims and entity revisions for every saved page;
    only unchanged pages may skip the more expensive entity property comparison.
    This phase never publishes a baseline. Graph/cache/index coverage and a fresh
    final validation of these proofs remain prerequisites for run completion.
    """
    if (
        run.lease_token is None
        or run.status != "running"
        or not all(
            callable(callback) for callback in (check_cancel, phase_checkpoint, progress_callback)
        )
    ):
        raise ValueError("Retained output verification requires a leased, cancellable worker")
    if (
        run.mapping_id,
        run.datatable_id,
        run.project_id,
        run.tenant_id,
        run.project_branch_id,
        run.source_transaction_id,
    ) != (
        mapping.id,
        table.id,
        mapping.project_id,
        mapping.tenant_id,
        mapping.project_branch_id,
        table.live_transaction_id,
    ):
        raise ValueError("Recovery worker run differs from its mapping scope or source")
    if type(page_size) is not int or not 1 <= page_size <= 2000:
        raise ValueError("Retained output verification requires a bounded page size")
    plan = deepcopy((run.execution_options or {}).get(BOUNDED_RECOVERY_OPTION))
    if not isinstance(plan, dict) or plan.get("version") != 1:
        raise ValueError("Missing bounded recovery input plan")
    progress = deepcopy(plan.get("entity_verification", {"version": 1, "pages": []}))
    if progress.get("version") != 1 or not isinstance(progress.get("pages"), list):
        raise ValueError("Unsupported retained output verification checkpoint")
    proof_context = entity_proof_context(projection_envelope, validation)
    saved_pages = progress["pages"]
    ordinal = claims = 0
    context = dict(
        mapping=mapping,
        table=table,
        plan=plan,
        projection_envelope=projection_envelope,
        check_cancel=check_cancel,
    )
    for saved in saved_pages:
        if (
            not isinstance(saved, dict)
            or saved.get("start") != ordinal
            or type(saved.get("count")) is not int
            or not 1 <= saved["count"] <= 2000
        ):
            raise ValueError("Retained verification pages are not a contiguous checkpoint")
        page, revisions = _read_page(session, start=ordinal, size=saved["count"], **context)
        if _proof(page, revisions, start=ordinal, contract=proof_context) != saved:
            raise ValueError("Previously verified retained output changed; refusing stale proof")
        ordinal = page.next_ordinal
        claims += len(revisions)
        # Release page read locks and refresh the lease without rewriting outputs.
        phase_checkpoint()
    if saved_pages and (progress.get("entities") != ordinal or progress.get("claims") != claims):
        raise ValueError("Retained verification counts differ from saved page proofs")
    if progress.get("complete") and ordinal != plan["prepared_rows"]:
        raise ValueError("Retained verification completion has missing pages")
    while ordinal < plan["prepared_rows"]:
        check_cancel()
        page, revisions = _read_page(session, start=ordinal, size=page_size, **context)
        verify_retained_entity_page(
            session,
            page=page,
            mapping=mapping,
            table=table,
            validation=validation,
            projection_envelope=projection_envelope,
            check_cancel=check_cancel,
        )
        saved_pages.append(_proof(page, revisions, start=ordinal, contract=proof_context))
        ordinal = page.next_ordinal
        claims += len(revisions)
        progress = {
            "version": 1,
            "pages": saved_pages,
            "entities": ordinal,
            "claims": claims,
            "complete": False,
        }
        # Preserve other phases' persisted budgets and before-images.
        current = run.execution_options[BOUNDED_RECOVERY_OPTION]
        run.execution_options = {
            **run.execution_options,
            BOUNDED_RECOVERY_OPTION: {**current, "entity_verification": progress},
        }
        session.add(run)
        phase_checkpoint()
        progress_callback("recovery.verify_entities", ordinal, plan["prepared_rows"])
    retained_claims = session.execute(
        text("""
        SELECT count(*) FROM tabular_materialization_run_keys
        WHERE run_id=CAST(:checkpoint AS uuid) AND generation=CAST(:generation AS uuid)
          AND kind='identifier_claim_id'
    """),
        {"checkpoint": plan["checkpoint_run_id"], "generation": plan["scratch_generation"]},
    ).scalar_one()
    if retained_claims != claims:
        raise ValueError("Retained claim ledger contains missing or unaccounted outputs")
    check_cancel()
    progress = {**progress, "entities": ordinal, "claims": claims, "complete": True}
    current = run.execution_options[BOUNDED_RECOVERY_OPTION]
    run.execution_options = {
        **run.execution_options,
        BOUNDED_RECOVERY_OPTION: {**current, "entity_verification": progress},
    }
    session.add(run)
    phase_checkpoint()
    return {"entities": ordinal, "claims": claims}


def _read_page(session, *, start, size, mapping, table, plan, projection_envelope, check_cancel):
    page = read_retained_binding_page(
        session,
        mapping=mapping,
        table=table,
        plan=plan,
        start_ordinal=start,
        page_size=size,
        check_cancel=check_cancel,
    )
    revisions = verify_retained_claim_page(
        session,
        page=page,
        mapping=mapping,
        table=table,
        plan=plan,
        projection_envelope=projection_envelope,
        check_cancel=check_cancel,
    )
    return page, revisions


def _proof(page, claim_revisions, *, start, contract):
    observations = {
        "contract": contract,
        "bindings": [
            {
                key: row[key]
                for key in (
                    "ordinal",
                    "entity_id",
                    "contribution_id",
                    "entity_revision",
                    "contribution_revision",
                    "row_key",
                    "identity_filter",
                    "payload",
                )
            }
            for row in page.rows
        ],
        "claims": claim_revisions,
    }
    digest = hashlib.sha256(
        json.dumps(observations, sort_keys=True, default=str, separators=(",", ":")).encode()
    ).hexdigest()
    return {
        "start": start,
        "count": len(page.rows),
        "claims": len(claim_revisions),
        "digest": digest,
    }


def entity_proof_context(projection_envelope, validation):
    """Canonical contract shared by original page verification and authenticated reuse."""
    return {
        "projection": {
            key: getattr(projection_envelope, key)
            for key in (
                "project_id",
                "tenant_id",
                "project_branch_id",
                "projector_id",
                "write_scope",
                "confidence",
                "review_status",
            )
        },
        "validation": {
            key: getattr(validation, key)
            for key in (
                "entity_type",
                "identity_columns",
                "allow_blank_identity_values",
                "name_column",
                "name_template",
                "name_template_tokens",
                "property_mappings",
                "time_series_properties",
                "row_filter",
                "aggregation",
            )
        },
    }
