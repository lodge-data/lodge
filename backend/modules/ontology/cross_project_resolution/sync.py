"""Schedule a native identity run when either project's source mappings refresh."""

from __future__ import annotations

import hashlib
import json
import uuid

from sqlalchemy import func, text
from sqlalchemy import select as sa_select
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, col, select

from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_scope import branch_scope_clause, exact_branch_scope_clause
from backend.core.ontology.owner_scope import owner_main_scope
from backend.models.knowledge.identity_resolution import EntityResolutionRun
from backend.models.knowledge.identity_resolution_constants import is_active_root_conflict
from backend.models.knowledge.relationship_type_definitions import RelationshipTypeDefinition
from backend.models.tables.tabular_ontology import (
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.models.tables.tabular_ontology_schemas import UNCHANGED_INPUT_OF_OPTION
from backend.modules.ontology.identity_resolution.contract_admin import active_contract_for_type
from backend.modules.ontology.identity_resolution.runs.automatic_runs import active_root_run
from backend.modules.ontology.identity_resolution.runs.policy_change_requests import (
    record_unstartable_request,
)
from backend.modules.ontology.identity_resolution.runs.run_requests import (
    create_queued_resolution_run,
)
from backend.modules.ontology.identity_resolution.types import InvalidResolutionContractError
from backend.modules.ontology.projection.materialization_dependencies import output_generation


def _source_versions(session, project_id, entity_type):
    """What each mapping of the type last produced: its version, schema and source content.

    A refresh that re-commits identical rows keeps its table transaction
    (``content_fingerprint``), and a load that found its input unchanged keeps
    the earlier load's output (``output_generation``), so neither changes
    anything here or queues a run. A load with no source transaction cannot
    show its input was unchanged, so it stands for itself.
    """

    mapping = TabularOntologyMapping
    run = TabularOntologyMaterializationRun
    with owner_main_scope(project_id, session):
        newest_first = func.row_number().over(
            partition_by=mapping.id, order_by=(col(run.completed_at).desc(), run.id)
        )
        ranked = (
            select(
                mapping.id.label("mapping_id"),
                mapping.version.label("version"),
                run.schema_fingerprint.label("schema"),
                run.id.label("run_id"),
                run.source_transaction_id.label("source_transaction_id"),
                run.execution_options[UNCHANGED_INPUT_OF_OPTION].label("unchanged_input_of"),
                newest_first.label("rank"),
            )
            .join(run, run.mapping_id == mapping.id)
            .where(
                mapping.project_id == project_id,
                mapping.mapping_config["entity_type"].astext == entity_type,
                run.project_id == project_id,
                col(run.status).in_(("completed", "completed_with_errors")),
                branch_scope_clause(mapping),
                branch_scope_clause(run),
            )
            .subquery()
        )
        rows = session.execute(
            sa_select(ranked).where(ranked.c.rank == 1).order_by(ranked.c.mapping_id)
        ).all()
    versions = []
    for row in rows:
        run_id, source = output_generation(row)
        versions.append((str(row.mapping_id), row.version, row.schema, source or run_id))
    return versions


def _queue_if_changed(session: Session, declaration: RelationshipTypeDefinition):
    project = declaration.project_id
    entity_type = declaration.from_entity_type
    if active_root_run(session, project_id=project, entity_type_name=entity_type):
        return None
    contract = active_contract_for_type(
        session, tenant_id=declaration.tenant_id, project_id=project, entity_type_name=entity_type
    )
    if not contract or not contract.enabled or contract.strategy != "probabilistic_auto":
        return None
    inputs = (
        _source_versions(session, project, entity_type),
        _source_versions(session, declaration.to_type_project_id, declaration.to_entity_type),
    )
    version = json.dumps([str(contract.id), contract.version, inputs], separators=(",", ":"))
    signature = hashlib.sha256(version.encode()).hexdigest()
    trigger: dict[str, object] = {
        "kind": "cross_project_identity_sync",
        "definition": str(declaration.id),
        "source_version": signature,
    }
    prior = session.exec(
        select(EntityResolutionRun.id)
        .where(
            EntityResolutionRun.project_id == project,
            exact_branch_scope_clause(EntityResolutionRun),
            col(EntityResolutionRun.metadata_json).contains({"requested": {"trigger": trigger}}),
        )
        .limit(1)
    ).first()
    if prior:
        return None
    try:
        run = create_queued_resolution_run(
            session,
            tenant_id=declaration.tenant_id,
            project_id=project,
            contract_id=contract.id,
            actor_id=declaration.created_by,
            use_contract_model_delegation=True,
            trigger=trigger,
            cross_project={
                "target_project_id": str(declaration.to_type_project_id),
                "link_relationship_type": declaration.name,
                "source_entity_type": entity_type,
            },
        )
    except InvalidResolutionContractError as exc:
        record_unstartable_request(
            session,
            contract=contract,
            project_id=project,
            actor_id=declaration.created_by,
            trigger=trigger,
            error=str(exc),
        )
        return None
    return run.id


def request_identity_syncs(session: Session) -> list[uuid.UUID]:
    declarations = session.exec(
        select(RelationshipTypeDefinition)
        .where(
            col(RelationshipTypeDefinition.identifies_same_entity).is_(True),
            col(RelationshipTypeDefinition.deprecated_at).is_(None),
            col(RelationshipTypeDefinition.created_by).is_not(None),
            exact_branch_scope_clause(RelationshipTypeDefinition),
        )
        .order_by(col(RelationshipTypeDefinition.id))
    ).all()
    queued = []
    for declaration in declarations:
        with tenant_scope(declaration.tenant_id):
            try:
                with session.begin_nested():
                    if not session.execute(
                        text("SELECT pg_try_advisory_xact_lock(hashtextextended(:id, 0))"),
                        {"id": str(declaration.id)},
                    ).scalar_one():
                        continue
                    run_id = _queue_if_changed(session, declaration)
            except IntegrityError as exc:
                if not is_active_root_conflict(exc):
                    raise
                continue
            if run_id:
                queued.append(run_id)
        session.commit()
    return queued
