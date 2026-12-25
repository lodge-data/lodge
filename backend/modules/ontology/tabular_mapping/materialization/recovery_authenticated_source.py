"""Reconstruct reclaimed scratch from authenticated pages and a fresh source graph."""

import hashlib
from contextlib import contextmanager
from itertools import zip_longest

from backend.modules.ontology.projection.materialization_baseline import _as_utc
from backend.modules.ontology.tabular_mapping.materialization import recovery_source_graph_revision
from backend.modules.ontology.tabular_mapping.materialization.interval_recovery import (
    apply_verified_interval_repairs,
)
from backend.modules.ontology.tabular_mapping.materialization.recovery_coverage import (
    verify_current_output_coverage,
)
from backend.modules.ontology.tabular_mapping.materialization.recovery_graph_source import (
    source_relationship_graph,
)
from backend.modules.ontology.tabular_mapping.materialization.recovery_saved_entities import (
    authenticate_saved_entity_page,
    require_authenticated_history,
)
from backend.modules.ontology.tabular_mapping.materialization.recovery_source import (
    RecoveryReadLimit,
)
from backend.modules.ontology.tabular_mapping.materialization.recovery_source_entities import (
    verify_source_entity_page,
)
from backend.modules.ontology.tabular_mapping.materialization.recovery_source_proof import (
    SourceOutputProof,
)
from backend.modules.ontology.tabular_mapping.materialization.recovery_source_relationships import (
    read_current_relationship_page,
)
from backend.modules.ontology.tabular_mapping.materialization.recovery_source_remainder import (
    verify_current_source_remainder,
)
from backend.modules.ontology.tabular_mapping.materialization.recovery_source_revision import (
    source_entity_revision,
)


@contextmanager
def authenticated_source_outputs(
    session,
    *,
    run,
    mapping,
    table,
    validation,
    resolved,
    entity_envelope,
    relationship_envelope,
    check_cancel,
    phase_checkpoint,
    progress_callback,
):
    """Preserve customer outputs; retain attempt-local proof until final publication.

    This path requires previously completed entity/graph verification and completed
    repairs. Any changed entity page or relationship interval fails closed. It does
    not replay a materialization, repair a new gap, or create a baseline itself.
    """
    pins = run.execution_options["bounded_recovery"]
    expected = require_authenticated_history(pins)
    if (
        pins.get("kind") != "authenticated_source"
        or run.status != "running"
        or run.lease_token is None
        or (
            run.mapping_id,
            run.datatable_id,
            run.project_id,
            run.tenant_id,
            run.project_branch_id,
            run.source_transaction_id,
        )
        != (
            mapping.id,
            table.id,
            mapping.project_id,
            mapping.tenant_id,
            mapping.project_branch_id,
            table.live_transaction_id,
        )
    ):
        raise ValueError("Authenticated reconstruction requires its scoped leased worker")
    common = dict(mapping=mapping, table=table, pins=pins, check_cancel=check_cancel)
    relation_args = dict(**common, resolved=resolved, projection_envelope=relationship_envelope)

    def record(complete, **observations):
        run.execution_options = {
            **run.execution_options,
            "bounded_recovery": {
                **run.execution_options["bounded_recovery"],
                "authenticated_source_verification": {
                    "version": 1,
                    "complete": complete,
                    "run_id": str(run.id),
                    **observations,
                },
            },
        }
        session.add(run)

    record(False)
    phase_checkpoint()
    source_audit = {}
    revision_digest = hashlib.sha256()
    with source_relationship_graph(
        session,
        mapping=mapping,
        table=table,
        validation=validation,
        resolved=resolved,
        transaction_id=run.source_transaction_id,
        check_cancel=check_cancel,
        audit=source_audit,
        limits=RecoveryReadLimit(),
        progress_callback=progress_callback,
    ) as graph:
        proof = SourceOutputProof(graph, check_cancel)
        for order, saved in zip_longest(
            graph.ordered_source_pages(), pins["entity_verification"]["pages"]
        ):
            if order is None or saved is None:
                raise ValueError("Complete source identity order differs from historical pages")
            candidates = authenticate_saved_entity_page(
                session,
                **common,
                source_order=order,
                saved=saved,
                validation=validation,
                projection_envelope=entity_envelope,
            )
            rows, claims = verify_source_entity_page(
                session,
                **common,
                page=candidates,
                validation=validation,
                projection_envelope=entity_envelope,
            )
            claim_ids = [key for key, _ in claims]
            revision = source_entity_revision(
                session,
                mapping=mapping,
                table=table,
                rows=rows,
                claim_ids=claim_ids,
                check_cancel=check_cancel,
            )
            proof.record_entity_page(rows, claim_ids, revision)
            revision_digest.update(revision.encode())
            phase_checkpoint()
            progress_callback(
                "recovery.authenticate_entity_outputs", proof.entities, expected["entities"]
            )
        if {"entities": proof.entities, "claims": proof.claims} != expected:
            raise ValueError("Authenticated current entity coverage differs from history")
        proof.verify_source_coverage(expected["entities"])
        cursor = ""
        while True:
            page = read_current_relationship_page(
                session, **relation_args, after_key=cursor, page_size=2000
            )
            if page.rows:
                for row, bounds in zip(page.rows, graph.match_page(page.rows), strict=True):
                    actual = tuple(
                        _as_utc(row[key]) if row[key] is not None else None
                        for key in ("valid_from", "valid_to")
                    )
                    if actual != bounds:
                        raise ValueError(
                            "Current interval differs from the completed source repair"
                        )
                revision = recovery_source_graph_revision.source_graph_revision(
                    session,
                    mapping=mapping,
                    rows=page.rows,
                    resolved=resolved,
                    check_cancel=check_cancel,
                )
                proof.record_relationship_page(page.rows, revision)
                revision_digest.update(revision.encode())
                cursor = page.next_key
                phase_checkpoint()
                progress_callback(
                    "recovery.verify_graph_outputs",
                    proof.relationships,
                    pins["graph_verification"]["relationships"],
                )
            if page.complete:
                break

        def coverage():
            counts = verify_current_source_remainder(
                session,
                **common,
                graph=graph,
                source_proof=proof,
                validation=validation,
                resolved=resolved,
            )
            if any(
                counts[key] != pins["graph_verification"][key]
                for key in ("entities", "relationships", "unresolved")
            ):
                raise ValueError("Fresh graph coverage differs from complete historical evidence")
            verify_current_output_coverage(
                session,
                mapping=mapping,
                table=table,
                plan=pins,
                source_proof=proof,
                expected_counts={**expected, "relationships": counts["relationships"]},
                check_cancel=check_cancel,
                progress_callback=progress_callback,
            )
            return counts

        counts = coverage()
        # Complete before-images are retained and checked by the original repair
        # implementation. History validation proves there is no remaining write.
        apply_verified_interval_repairs(
            session,
            run=run,
            mapping=mapping,
            table=table,
            changes=[],
            mapping_fingerprint=pins["mapping_fingerprint"],
            phase_checkpoint=phase_checkpoint,
            progress_callback=progress_callback,
        )

        def revalidate():
            verified = 0
            for rows, claims, revision in proof.entity_pages():
                if (
                    source_entity_revision(
                        session,
                        mapping=mapping,
                        table=table,
                        rows=rows,
                        claim_ids=claims,
                        check_cancel=check_cancel,
                    )
                    != revision
                ):
                    raise ValueError("Authenticated entity witnesses changed before completion")
                verified += len(rows)
                phase_checkpoint()
                progress_callback("recovery.revalidate_entities", verified, proof.entities)
            verified = 0
            for after, last, count, revision in proof.relationship_pages():
                page = read_current_relationship_page(
                    session, **relation_args, after_key=after, page_size=count
                )
                if (
                    len(page.rows) != count
                    or page.next_key != last
                    or recovery_source_graph_revision.source_graph_revision(
                        session,
                        mapping=mapping,
                        rows=page.rows,
                        resolved=resolved,
                        check_cancel=check_cancel,
                    )
                    != revision
                ):
                    raise ValueError("Authenticated graph witnesses changed before completion")
                verified += count
                phase_checkpoint()
                progress_callback("recovery.revalidate_graph", verified, proof.relationships)
            coverage()
            record(
                True,
                source=source_audit,
                entities=proof.entities,
                claims=proof.claims,
                relationships=proof.relationships,
                unresolved=counts["unresolved"],
                entity_pages=proof.pages,
                relationship_pages=proof.graph_pages,
                revision_digest=revision_digest.hexdigest(),
            )

        yield expected, counts, revalidate
