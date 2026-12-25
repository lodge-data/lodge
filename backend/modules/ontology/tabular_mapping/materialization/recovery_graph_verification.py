"""Leased source-backed graph verification followed by bounded interval repair."""

from copy import deepcopy
from dataclasses import asdict
from datetime import datetime
from uuid import UUID

from backend.modules.ontology.projection.materialization_baseline import _as_utc
from backend.modules.ontology.projection.materialization_run_cancellation import (
    BOUNDED_RECOVERY_OPTION,
)
from backend.modules.ontology.tabular_mapping.common import _json_hash
from backend.modules.ontology.tabular_mapping.materialization.interval_recovery import (
    VerifiedIntervalRepair,
    apply_verified_interval_repairs,
)
from backend.modules.ontology.tabular_mapping.materialization.recovery_checkpoint import (
    read_retained_binding_page,
)
from backend.modules.ontology.tabular_mapping.materialization.recovery_coverage import (
    verify_current_output_coverage,
)
from backend.modules.ontology.tabular_mapping.materialization.recovery_graph_source import (
    source_relationship_graph,
    verify_source_graph_remainder,
)
from backend.modules.ontology.tabular_mapping.materialization.recovery_relationships import (
    verify_retained_relationship_page,
)


def recover_retained_graph(
    session,
    *,
    run,
    mapping,
    table,
    validation,
    resolved,
    projection_envelope,
    verified_entity_counts,
    check_cancel,
    phase_checkpoint,
    progress_callback,
    limits,
    page_size=2000,
    max_repairs=1000,
):
    """Verify the entire source/current graph before changing any proven date gap.

    Retries reconstruct the bounded source graph and recheck every output. They
    do not trust a saved UUID cursor into mutable outputs. The interval writer
    retains its original before-images and budget across partial commits. This
    function completes only its graph phase, never the materialization run.
    """
    if (
        run.status != "running"
        or run.lease_token is None
        or not all(callable(f) for f in (check_cancel, phase_checkpoint, progress_callback))
        or type(page_size) is not int
        or not 1 <= page_size <= 2000
        or type(max_repairs) is not int
        or not 0 <= max_repairs <= 1000
        or set(verified_entity_counts) != {"entities", "claims"}
        or any(type(n) is not int or n < 0 for n in verified_entity_counts.values())
    ):
        raise ValueError("Graph recovery requires a bounded leased verification worker")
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
        raise ValueError("Graph recovery worker is outside its mapping scope or source")
    plan = deepcopy((run.execution_options or {}).get(BOUNDED_RECOVERY_OPTION))
    if not isinstance(plan, dict) or plan.get("version") != 1:
        raise ValueError("Graph recovery requires a pinned recovery plan")
    read_retained_binding_page(
        session,
        mapping=mapping,
        table=table,
        plan=plan,
        start_ordinal=plan["prepared_rows"],
        page_size=1,
        check_cancel=check_cancel,
    )
    if verified_entity_counts["entities"] != plan["prepared_rows"]:
        raise ValueError("Verified entity coverage differs from the graph source plan")
    budget = {"source": asdict(limits), "max_repairs": max_repairs}
    if plan.get("graph_budget", budget) != budget:
        raise ValueError("Graph recovery retry cannot replace its saved resource budget")
    _require_inactive_dependencies(session, mapping, plan)
    previous_repairs = plan.get("interval_repair", {})
    if len(previous_repairs.get("changes", [])) > max_repairs:
        raise ValueError("Saved interval work exceeds the recovery repair budget")
    proof = {"version": 1, "complete": False, "relationships": 0, "source": {}, "pages": []}

    def checkpoint(stage):
        current = run.execution_options[BOUNDED_RECOVERY_OPTION]
        run.execution_options = {
            **run.execution_options,
            BOUNDED_RECOVERY_OPTION: {
                **current,
                "graph_budget": budget,
                "graph_verification": deepcopy(proof),
            },
        }
        session.add(run)
        check_cancel()
        phase_checkpoint()
        progress_callback(stage, proof["relationships"], None)

    checkpoint("recovery.verify_graph_source")
    changes = []
    with source_relationship_graph(
        session,
        mapping=mapping,
        table=table,
        validation=validation,
        resolved=resolved,
        transaction_id=run.source_transaction_id,
        check_cancel=check_cancel,
        audit=proof["source"],
        limits=limits,
        progress_callback=progress_callback,
    ) as graph:
        cursor = ""
        while True:
            page = verify_retained_relationship_page(
                session,
                mapping=mapping,
                table=table,
                plan=plan,
                resolved=resolved,
                projection_envelope=projection_envelope,
                check_cancel=check_cancel,
                after_key=cursor,
                page_size=page_size,
            )
            if page.rows:
                bounds = graph.match_page(page.rows)
                for row, expected in zip(page.rows, bounds, strict=True):
                    actual = tuple(
                        _as_utc(row[key]) if row[key] is not None else None
                        for key in ("valid_from", "valid_to")
                    )
                    if actual == expected:
                        continue
                    if (
                        None in actual
                        or expected[0] > actual[0]
                        or expected[1] < actual[1]
                        or len(changes) >= max_repairs
                    ):
                        raise ValueError("Graph dates need unsupported or over-budget corrections")
                    changes.append(
                        VerifiedIntervalRepair(
                            relationship_id=UUID(row["id"]),
                            from_entity_id=row["source"]["entity_id"],
                            to_entity_id=row["target"]["entity_id"],
                            relationship_type=row["relationship_type"],
                            expected_updated_at=_as_utc(row["updated_at"]),
                            valid_from=expected[0],
                            valid_to=expected[1],
                        )
                    )
                proof["pages"].append(
                    {
                        "after_key": cursor,
                        "next_key": page.next_key,
                        "count": len(page.rows),
                        "digest": _json_hash(
                            _original_revisions(page.rows, previous_repairs.get("backups", {}))
                        ),
                    }
                )
                proof["relationships"] += len(page.rows)
                cursor = page.next_key
                checkpoint("recovery.verify_graph_outputs")
            if page.complete:
                break
        counts = verify_source_graph_remainder(
            session,
            graph=graph,
            mapping=mapping,
            table=table,
            plan=plan,
            resolved=resolved,
            check_cancel=check_cancel,
        )
        verify_current_output_coverage(
            session,
            mapping=mapping,
            table=table,
            plan=plan,
            expected_counts={**verified_entity_counts, "relationships": counts["relationships"]},
            check_cancel=check_cancel,
            progress_callback=progress_callback,
        )
    # All graph membership/provenance and unresolved/source coverage checks have
    # succeeded before the first production output update is permitted.
    repaired = apply_verified_interval_repairs(
        session,
        run=run,
        mapping=mapping,
        table=table,
        changes=changes,
        mapping_fingerprint=plan["mapping_fingerprint"],
        phase_checkpoint=phase_checkpoint,
        progress_callback=progress_callback,
    )
    _require_inactive_dependencies(session, mapping, plan)
    proof.update(counts, complete=True, repaired_relationships=repaired)
    checkpoint("recovery.graph_verified")
    return counts


def revalidate_graph_proof(
    session,
    *,
    run,
    mapping,
    table,
    resolved,
    projection_envelope,
    check_cancel,
    phase_checkpoint,
    progress_callback,
    verified_entity_counts,
    source_graph=None,
):
    """Recheck every observed revision before final publication, without source I/O."""
    plan = (run.execution_options or {}).get(BOUNDED_RECOVERY_OPTION, {})
    proof = plan.get("graph_verification", {})
    if (
        run.status != "running"
        or run.lease_token is None
        or proof.get("version") != 1
        or not proof.get("complete")
        or not all(callable(f) for f in (check_cancel, phase_checkpoint, progress_callback))
    ):
        raise ValueError("Graph final validation requires a complete leased phase proof")
    _require_inactive_dependencies(session, mapping, plan)
    if (
        run.mapping_id,
        run.datatable_id,
        run.project_id,
        run.tenant_id,
        run.project_branch_id,
        run.source_transaction_id,
        run.schema_fingerprint,
    ) != (
        mapping.id,
        table.id,
        mapping.project_id,
        mapping.tenant_id,
        mapping.project_branch_id,
        table.live_transaction_id,
        mapping.schema_fingerprint,
    ):
        raise ValueError("Graph final validation run is outside its source scope")
    backups = plan.get("interval_repair", {}).get("backups", {})
    cursor, count = "", 0
    for saved in proof.get("pages", []):
        if saved.get("after_key") != cursor or not 1 <= saved.get("count", 0) <= 2000:
            raise ValueError("Graph proof pages are not a contiguous retained traversal")
        page = verify_retained_relationship_page(
            session,
            mapping=mapping,
            table=table,
            plan=plan,
            resolved=resolved,
            projection_envelope=projection_envelope,
            check_cancel=check_cancel,
            after_key=cursor,
            page_size=saved["count"],
        )
        if source_graph is not None:
            bounds = source_graph.match_page(page.rows)
            for row, expected in zip(page.rows, bounds, strict=True):
                actual = tuple(
                    _as_utc(row[key]) if row[key] is not None else None
                    for key in ("valid_from", "valid_to")
                )
                if actual != expected:
                    raise ValueError("Completed graph dates differ from current source proof")
        rows = _original_revisions(page.rows, backups)
        if _json_hash(rows) != saved.get("digest"):
            raise ValueError("Previously verified graph output changed before publication")
        if page.next_key != saved.get("next_key") or len(page.rows) != saved["count"]:
            raise ValueError("Graph proof page coverage changed")
        cursor = page.next_key
        count += len(page.rows)
        check_cancel()
        phase_checkpoint()
        progress_callback("recovery.recheck_graph", count, proof["relationships"])
    final = verify_retained_relationship_page(
        session,
        mapping=mapping,
        table=table,
        plan=plan,
        resolved=resolved,
        projection_envelope=projection_envelope,
        check_cancel=check_cancel,
        after_key=cursor,
        page_size=1,
    )
    if final.rows or count != proof.get("relationships"):
        raise ValueError("Graph final coverage differs from its source-backed proof")
    coverage = verify_current_output_coverage(
        session,
        mapping=mapping,
        table=table,
        plan=plan,
        expected_counts={**verified_entity_counts, "relationships": count},
        check_cancel=check_cancel,
        progress_callback=progress_callback,
    )
    _require_inactive_dependencies(session, mapping, plan)
    return coverage


def _original_revisions(rows, backups):
    observations = deepcopy(rows)
    for row in observations:
        if row["id"] not in backups:
            continue
        backup = backups[row["id"]]
        current = {
            key: _as_utc(row[key]).isoformat() if row[key] else None
            for key in ("valid_from", "valid_to", "updated_at")
        }
        if current != backup["after"]:
            raise ValueError("Repaired graph output changed after its committed backup")
        # Normalize every repaired row to its original observation, including a
        # page mixing earlier committed repairs with this attempt's new repairs.
        for key, value in backup["before"].items():
            row[key] = datetime.fromisoformat(value) if value else None
    return observations


def _require_inactive_dependencies(session, mapping, plan):
    from backend.modules.ontology.projection.materialization_dependencies import (
        relationship_dependency_fingerprint,
    )

    actual = relationship_dependency_fingerprint(session, mapping=mapping)
    if actual != plan["relationship_dependencies"] or any(
        item["latest_run_status"] in {"queued", "running", "stalled"} for item in actual
    ):
        raise ValueError("Recovery relationship inputs changed or have active materialization")


def completed_graph_counts(plan, verified_entity_counts):
    """Select a fully verified phase; its outputs still require fresh validation."""
    proof = plan.get("graph_verification", {})
    if proof.get("complete") is not True:
        return None
    counts = {key: proof.get(key) for key in ("entities", "relationships", "unresolved")}
    source = proof.get("source", {})
    if (
        proof.get("version") != 1
        or any(type(value) is not int or value < 0 for value in counts.values())
        or counts["entities"] != verified_entity_counts["entities"]
        or counts["entities"] != plan["prepared_rows"]
        or source.get("complete") is not True
        or source.get("source", {}).get("complete") is not True
        or source.get("pairs") != counts["relationships"] + counts["unresolved"]
    ):
        raise ValueError("Completed graph phase has inconsistent source coverage")
    return counts


def revalidate_source_graph_proof(session, *, validation, limits, **args):
    """Recheck a completed phase against fresh source and current outputs once.

    A saved page digest cannot prove that a formerly absent target is still
    absent. Reconstruct the bounded source graph, match every current edge while
    validating its saved revision, and verify all remaining target/ledger pairs.
    This path never repairs outputs or skips pages based on a saved cursor.
    """
    plan = args["run"].execution_options["bounded_recovery"]
    expected = completed_graph_counts(plan, args["verified_entity_counts"])
    if expected is None or plan.get("graph_budget", {}).get("source") != asdict(limits):
        raise ValueError("Completed graph resume requires its original source budget")
    with source_relationship_graph(
        session,
        mapping=args["mapping"],
        table=args["table"],
        validation=validation,
        resolved=args["resolved"],
        transaction_id=args["run"].source_transaction_id,
        check_cancel=args["check_cancel"],
        audit={},
        limits=limits,
        progress_callback=args["progress_callback"],
    ) as graph:
        revalidate_graph_proof(session, **args, source_graph=graph)
        counts = verify_source_graph_remainder(
            session,
            graph=graph,
            mapping=args["mapping"],
            table=args["table"],
            plan=plan,
            resolved=args["resolved"],
            check_cancel=args["check_cancel"],
        )
        if counts != expected:
            raise ValueError("Completed graph source coverage changed before publication")
        return counts
