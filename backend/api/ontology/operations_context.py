"""Batch context-hydration for operation run reads."""

from __future__ import annotations

import copy
import uuid
from dataclasses import dataclass
from typing import Any

from sqlmodel import Session, col, select

from backend.api.ontology.operation_graph_visibility import (
    graph_snapshot_ids,
    graph_snapshot_visible,
    load_caller_entities,
    load_relationships,
    temporal_sources_visibility,
    temporal_sources_visible,
)
from backend.api.ontology.operations_schemas import OperationRunRead
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.ontology_operations import (
    REVIEW_PENDING_RUN_STATUSES,
    OntologyOperationRun,
    OntologyOperationTypeDefinition,
)
from backend.models.knowledge.operation_progress import OperationProgress
from backend.modules.assets.types import AssetKind
from backend.modules.managed_pipelines.run_file_deliverables import run_file_deliverables
from backend.modules.ontology.operations import derive_editable_surface
from backend.modules.ontology.operations.approver_policy import (
    RunApprover,
    allow_self_approval,
    can_approve,
)
from backend.modules.ontology.operations.endpoint_disclosure import unreadable_endpoint_runs
from backend.modules.ontology.operations.execution_cancellation import pending_cancellation_requests
from backend.modules.ontology.operations.external_task_verification_dispositions import (
    build_verification_traceability,
    verification_assessment,
    verification_dispositions_by_run,
)
from backend.modules.ontology.operations.external_task_verification_refresh import (
    verification_refresh_statuses,
    verification_subject_entity_ids,
)
from backend.modules.ontology.operations.input_snapshots import SNAPSHOT_INDEX_KEY
from backend.modules.ontology.operations.model_result_access import unreadable_model_results
from backend.modules.ontology.operations.output_review import review_version
from backend.modules.ontology.operations.policy import review_decisions
from backend.modules.ontology.operations.protected_values import (
    WITHHELD_ERROR,
    withheld_disclosure_ids,
)
from backend.modules.ontology.operations.run_queries import (
    operational_rule_proposed_run_ids,
)
from backend.modules.ontology.operations.run_users import (
    run_people,
    user_label,
    users_in_scope,
)
from backend.modules.ontology.record_rendering import admit_rendered, entity_fields
from backend.modules.permissions.data_access.record_admission import hidden_ids
from backend.modules.permissions.disclosure import is_public_disclosure


def _run_reads_with_context(
    session: Session,
    runs: list[OntologyOperationRun],
    *,
    caller_capabilities: frozenset[str],
    approver: RunApprover | None = None,
    users_by_id: dict[uuid.UUID, User] | None = None,
) -> list[OperationRunRead]:
    """Batch-attach operation, target, and people's names to run reads.

    The proposer, the approver, the executor, and the output reviewer are
    resolved in one ``users`` query for the whole page. A caller that names
    more people beside the runs (their events' actors, say) reads them all in
    that one query with :func:`users_in_scope` and passes ``users_by_id``.

    Entities are read on the caller's governed session, so row-level security
    decides which targets, referenced entities and graph inputs the caller can
    see, and protected values appear only when the caller may read them.
    ``caller_capabilities`` decides approval and whether reviewers see emails.

    ``approver`` fills ``can_approve`` so review surfaces can hide decisions the
    caller would be refused. Omitted, ``can_approve`` stays unset (unknown).
    """
    temporal_visibility = temporal_sources_visibility(session, runs)
    type_ids = {run.operation_type_id for run in runs}
    entity_ids = {run.target_entity_id for run in runs}
    graph_entity_ids_by_run: dict[uuid.UUID, set[uuid.UUID]] = {}
    graph_relationship_ids_by_run: dict[uuid.UUID, set[uuid.UUID]] = {}
    invalid_graph_snapshot_runs: set[uuid.UUID] = set()
    verification_entity_ids_by_run: dict[uuid.UUID, set[uuid.UUID]] = {}
    invalid_verification_runs: set[uuid.UUID] = set()
    relationship_ids: set[uuid.UUID] = set()
    for run in runs:
        for value in (run.parameters or {}).values():
            try:
                entity_ids.add(uuid.UUID(str(value)))
            except (TypeError, ValueError, AttributeError):
                continue
        graph_entity_ids, graph_relationship_ids, graph_snapshot_valid = graph_snapshot_ids(run)
        if not graph_snapshot_valid:
            invalid_graph_snapshot_runs.add(run.id)
        graph_entity_ids_by_run[run.id] = graph_entity_ids
        graph_relationship_ids_by_run[run.id] = graph_relationship_ids
        entity_ids.update(graph_entity_ids)
        relationship_ids.update(graph_relationship_ids)
        verification_entity_ids, verification_valid = verification_subject_entity_ids(run)
        verification_entity_ids_by_run[run.id] = verification_entity_ids
        entity_ids.update(verification_entity_ids)
        if not verification_valid:
            invalid_verification_runs.add(run.id)
    # Reviewer surfaces attach what a held run produced; only pending runs
    # carry deliverables, so the lookup is scoped to them.
    deliverables_by_pipeline_run = run_file_deliverables(
        session,
        {
            run.managed_pipeline_run_id
            for run in runs
            if run.status in REVIEW_PENDING_RUN_STATUSES and run.managed_pipeline_run_id is not None
        },
    )
    types_by_id = (
        {
            row.id: row
            for row in session.exec(
                select(OntologyOperationTypeDefinition).where(
                    col(OntologyOperationTypeDefinition.id).in_(type_ids)
                )
            ).all()
        }
        if type_ids
        else {}
    )
    entities_by_id = load_caller_entities(session, entity_ids)
    relationships_by_id = load_relationships(session, relationship_ids)
    if users_by_id is None:
        users_by_id = users_in_scope(session, runs, run_people(runs))
    progress_by_run = (
        {
            row.operation_id: row
            for row in session.exec(
                select(OperationProgress).where(
                    col(OperationProgress.operation_id).in_({run.id for run in runs})
                )
            ).all()
        }
        if runs
        else {}
    )
    # Every entity is rendered ONCE, before verification checks and the loop.
    # The labels, the editable values, verification refresh and the withheld
    # signal for error/result all derive from the same batched render.
    renders = _render_entity_contexts(session, entities_by_id)
    rendered_by_id = renders.rendered
    entities_by_id = {
        entity_id: entity
        for entity_id, entity in entities_by_id.items()
        if entity_id in rendered_by_id
    }
    withheld_ids = renders.withheld_ids
    verification_refresh_by_run = verification_refresh_statuses(
        session,
        runs,
        entities_by_id=entities_by_id,
        withheld_ids=withheld_ids,
    )
    verification_dispositions = (
        verification_dispositions_by_run(
            session,
            [run for run in runs if run.id in verification_refresh_by_run],
        )
        if verification_refresh_by_run
        else {}
    )
    withheld_relationships = withheld_relationship_ids(session, relationships_by_id)
    unreadable_runs = unreadable_model_results(session, runs) | unreadable_endpoint_runs(
        session, runs
    )
    # Batch-check operational rule firings once before the per-run loop so
    # ``can_approve`` never issues an N+1 query per pending run.
    rule_runs_needing_self_approval_check = (
        [
            run
            for run in runs
            if run.status in REVIEW_PENDING_RUN_STATUSES
            and run.proposed_by_kind == "operational_rule"
            and (op_type := types_by_id.get(run.operation_type_id)) is not None
            and not allow_self_approval(op_type)
            and approver.user_id in (run.proposed_by, run.executed_by)
        ]
        if approver is not None and "operation.run.approve" in caller_capabilities
        else []
    )
    automation_proposed_run_ids = (
        operational_rule_proposed_run_ids(session, rule_runs_needing_self_approval_check)
        if rule_runs_needing_self_approval_check
        else set()
    )

    public = is_public_disclosure()
    cancellation_requests = pending_cancellation_requests(session, runs)
    reads: list[OperationRunRead] = []
    for run in runs:
        read = OperationRunRead.model_validate(run)
        if read.cancel_requested_at is None:
            read.cancel_requested_at = cancellation_requests.get(run.id)
        operation_type = types_by_id.get(run.operation_type_id)
        target = entities_by_id.get(run.target_entity_id)
        if operation_type is not None:
            read.operation_name = operation_type.name
            read.operation_display_name = operation_type.display_name
            read.execution_adapter = operation_type.execution_adapter
            read.parameter_schema = operation_type.parameter_schema or {}
            read.effect_schema = operation_type.effect_schema or {}
            read.review_decisions = review_decisions(operation_type)
            if approver is not None:
                read.can_approve = can_approve(
                    session,
                    operation_type=operation_type,
                    run=run,
                    approver=approver,
                    capabilities=caller_capabilities,
                    automation_proposed_run_ids=automation_proposed_run_ids,
                )
            if target is not None:
                read.editable_fields = derive_editable_surface(
                    operation_type,
                    run,
                    target,
                    rendered_properties=rendered_by_id[target.id]["properties"],
                    values_withheld=target.id in withheld_ids,
                )
                for field in read.editable_fields.parameters:
                    try:
                        referenced = entities_by_id.get(uuid.UUID(str(field.value)))
                    except (TypeError, ValueError, AttributeError):
                        referenced = None
                    if (
                        referenced is not None
                        and referenced.project_id == run.project_id
                        and referenced.tenant_id == run.tenant_id
                    ):
                        # Only an entity the caller can read is resolved.
                        field.resolved_entity_name = rendered_by_id[referenced.id]["canonical_name"]
        if target is not None:
            read.target_entity_name = rendered_by_id[target.id]["canonical_name"]
            if target.id in withheld_ids:
                _withhold_parameters(read)
                # ``error`` and ``result`` are built by the execution path, which
                # reads the REAL properties under the operation's authority -- and
                # several of its messages interpolate the offending value
                # ("email recipient {value!r} is not an address"). Returning them
                # verbatim hands back through the failure report exactly what the
                # editable surface just withheld, on the same route and the same
                # read-grade gate. The reader still learns THAT the run failed.
                if read.error is not None:
                    read.error = WITHHELD_ERROR
                # result is a non-optional dict on the wire, so it empties
                # rather than nulls. The reader is not left guessing: the editable
                # surface on the same payload already shows the redaction.
                read.result = {}
                read.result_withheld = True
        else:
            # The caller cannot see the target at all, so not what the run
            # would write to it either.
            _withhold_parameters(read)
        if not graph_snapshot_visible(
            run,
            entity_ids=graph_entity_ids_by_run.get(run.id, set()),
            relationship_ids=graph_relationship_ids_by_run.get(run.id, set()),
            ids_valid=run.id not in invalid_graph_snapshot_runs,
            entities_by_id=entities_by_id,
            relationships_by_id=relationships_by_id,
            withheld_entity_ids=withheld_ids,
            withheld_relationships=withheld_relationships,
        ) or not temporal_visibility.get(run.id, False):
            # A graph evaluation result describes a frozen copy of every input.
            # It is visible only when the reader can see every entity and edge;
            # partial snapshots would both leak data and misrepresent the audit.
            read.result = {}
            read.result_withheld = True
            read.error = WITHHELD_ERROR if read.error else None
        # A failed function rolls its input snapshot back with its effects. Its
        # error may quote any input, so it cannot be disclosed without a receipt.
        if (
            run.status == "failed"
            and run.error
            and (
                run.function_source_sha256
                or (operation_type and operation_type.execution_adapter == "function")
            )
            and SNAPSHOT_INDEX_KEY not in (run.result or {})
        ):
            read.error = WITHHELD_ERROR
            read.result_withheld = True
        verification_entity_ids = verification_entity_ids_by_run.get(run.id, set())
        verification_entities = [
            entities_by_id.get(entity_id) for entity_id in verification_entity_ids
        ]
        verification_entities_in_scope = all(
            candidate is not None
            and candidate.project_id == run.project_id
            and candidate.tenant_id == run.tenant_id
            for candidate in verification_entities
        )
        if (
            run.id in invalid_verification_runs
            or not verification_entities_in_scope
            or verification_entity_ids.intersection(withheld_ids)
        ):
            read.result = {}
            read.result_withheld = True
        elif not read.result_withheld and (refresh := verification_refresh_by_run.get(run.id)):
            read.result = copy.deepcopy(read.result)
            external = read.result["resource_task"]["external_task"]
            external["verification_refresh"] = refresh
            assessment = verification_assessment(run)
            if assessment is not None:
                external["verification_traceability"] = build_verification_traceability(
                    assessment=assessment,
                    refresh=refresh,
                    dispositions=verification_dispositions.get(run.id, []),
                )
        if run.status in REVIEW_PENDING_RUN_STATUSES and not read.parameters_withheld:
            read.review_version = review_version(run)
        # Emails are an address book; a read-grade member gets names only.
        with_email = "operation.run.approve" in caller_capabilities
        read.proposed_by_display_name = user_label(
            users_by_id, run.proposed_by, with_email=with_email
        )
        read.approved_by_display_name = user_label(
            users_by_id, run.approved_by, with_email=with_email
        )
        read.executed_by_display_name = user_label(
            users_by_id, run.executed_by, with_email=with_email
        )
        read.output_reviewed_by_display_name = user_label(
            users_by_id, run.output_reviewed_by, with_email=with_email
        )
        if run.managed_pipeline_run_id is not None:
            read.run_deliverables = deliverables_by_pipeline_run.get(
                run.managed_pipeline_run_id, []
            )
        progress = progress_by_run.get(run.id)
        if progress is not None:
            read.progress_status = progress.status
            read.progress_stage = progress.stage
            read.progress_detail = progress.detail
            read.progress_stages_completed = progress.stages_completed
        if run.id in unreadable_runs:
            _withhold_parameters(read)
            read.result = {}
            read.result_withheld = True
            read.error = WITHHELD_ERROR if read.error else None
        if public or read.result_withheld:
            # Historical citations have arbitrary labels and locators, without
            # an immutable disclosure index. Keep their full audit in Lodge.
            read.source_refs = []
            read.source_refs_withheld = True
        if public or read.parameters_withheld or read.result_withheld:
            read.progress_detail_withheld = bool(read.progress_detail)
            read.progress_detail = None
        reads.append(read)

    return reads


def _withhold_parameters(read: OperationRunRead) -> None:
    """Hide what the run would write when the caller may not read the target.

    Parameters are the values the effects write to the target's properties, so
    returning them to a caller whose view of those properties is withheld
    would disclose them through the run instead. Keys stay, so the reader sees
    what the run touches; values (absent, never a placeholder), the editable
    surface, and the review version (a hash of the values) do not.
    """
    read.parameters = dict.fromkeys(read.parameters)
    read.parameters_withheld = True
    # The saved decision includes the real object state and conditions derived
    # from the target's complete values. It is evidence, not public schema.
    read.policy_decision = {}
    read.policy_decision_withheld = True
    if read.editable_fields is not None:
        for field in read.editable_fields.parameters:
            field.value = None
            field.readonly = True
            field.resolved_entity_name = None


@dataclass(frozen=True)
class EntityRenders:
    """Each entity rendered once for the caller, and which had values withheld."""

    rendered: dict[uuid.UUID, dict[str, Any]]
    withheld_ids: set[uuid.UUID]


def _render_entity_contexts(
    session: Session,
    entities_by_id: dict[uuid.UUID, Entity],
) -> EntityRenders:
    """Render every governed entity once, with the protected values it may read.

    ``withheld_ids`` names the entities with a protected value the caller is not
    cleared for: their execution errors and results may quote it, and their
    absent fields must not be submittable from the reviewer form. An entity a
    public read refuses is left out of ``rendered`` entirely.
    """

    by_project: dict[uuid.UUID, list[Entity]] = {}
    for entity in entities_by_id.values():
        by_project.setdefault(entity.project_id, []).append(entity)
    rendered: dict[uuid.UUID, dict[str, Any]] = {}
    for project_id, entities in by_project.items():
        for row in admit_rendered(
            session,
            AssetKind.ENTITY,
            project_id,
            [entity_fields(entity) for entity in entities],
        ):
            rendered[row["id"]] = row
    withheld: set[uuid.UUID] = set()
    for project_id, entities in by_project.items():
        withheld |= withheld_disclosure_ids(
            session,
            project_id,
            AssetKind.ENTITY,
            [entity.id for entity in entities if entity.id in rendered],
        )
    return EntityRenders(rendered, withheld)


def withheld_relationship_ids(
    session: Session,
    relationships_by_id: dict[uuid.UUID, EntityRelationship],
) -> set[uuid.UUID]:
    """Relationships with a protected value withheld from the caller, or refused.

    A relationship a public read refuses as a whole counts as withheld too.
    """

    withheld: set[uuid.UUID] = set()
    by_project: dict[uuid.UUID, list[uuid.UUID]] = {}
    for relationship_id, relationship in relationships_by_id.items():
        by_project.setdefault(relationship.project_id, []).append(relationship_id)
    for project_id, ids in by_project.items():
        withheld |= withheld_disclosure_ids(session, project_id, AssetKind.RELATIONSHIP, ids)
        withheld |= hidden_ids(session, project_id, AssetKind.RELATIONSHIP, ids)
    return withheld


def graph_snapshot_readable(session: Session, run: OntologyOperationRun) -> bool:
    """``graph_snapshot_visible`` for one run, loading only what its graph covers."""

    entity_ids, relationship_ids, ids_valid = graph_snapshot_ids(run)
    if not ids_valid:
        return False
    entities_by_id = load_caller_entities(session, entity_ids)
    relationships_by_id = load_relationships(session, relationship_ids)
    renders = _render_entity_contexts(session, entities_by_id)
    return temporal_sources_visible(session, run) and graph_snapshot_visible(
        run,
        entity_ids=entity_ids,
        relationship_ids=relationship_ids,
        ids_valid=ids_valid,
        entities_by_id={
            entity_id: entity
            for entity_id, entity in entities_by_id.items()
            if entity_id in renders.rendered
        },
        relationships_by_id=relationships_by_id,
        withheld_entity_ids=renders.withheld_ids,
        withheld_relationships=withheld_relationship_ids(session, relationships_by_id),
    )
