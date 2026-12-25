"""Create independent configured assets through their ordinary governed session."""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from copy import deepcopy
from typing import Any

from fastapi import HTTPException
from sqlmodel import Session, col, select

from backend.core.auth.api_key_origin import api_key_origin_scope
from backend.core.auth.base import AuthUser
from backend.models.assets.edges import EmitterEnvelope
from backend.modules.assets import AssetKind, get_kind, model_for
from backend.modules.assets.lifecycle_events import publish_asset_created
from backend.modules.library.operations import ItemRef
from backend.modules.library.transfers.admission import (
    assert_transfer_format,
    evidence,
    source_or_404,
)
from backend.modules.library.transfers.configuration import configuration
from backend.modules.lineage.service import record_edge


@contextmanager
def copy_input_scope(
    session: Session, project_id: uuid.UUID, user: AuthUser, kind: str, target_id: uuid.UUID
) -> Iterator[None]:
    from backend.modules.permissions.data_access.grant_inputs import grant_input_writer

    with api_key_origin_scope([user.api_key_id] if user.api_key_id else []):
        if user.principal_kind == "user":
            with grant_input_writer(
                session, project_id, uuid.UUID(user.user_id), kind=kind, target_ids=[target_id]
            ):
                yield
        else:
            # Keep the actual machine identity. A copy grants no governance
            # authority; protected-input triggers still reject unauthorized data.
            yield


def copy_name(kind: AssetKind, name: str, identity: uuid.UUID) -> str:
    model: Any = model_for(kind)
    column = get_kind(kind).name_column
    maximum = getattr(model.__table__.columns[column].type, "length", None)
    proposed = f"{name} (copy {identity.hex[:8]})"
    # The new label is generated; the complete original name remains on the
    # source and in the copy's provenance rather than being silently clipped.
    return proposed if maximum is None or len(proposed) <= maximum else f"Copy {identity}"


def _new_values(kind: AssetKind, source: Any, user: AuthUser) -> dict[str, Any]:
    values = configuration(kind, source)
    identifier = uuid.uuid4()
    name_column = get_kind(kind).name_column
    values.update(
        id=identifier,
        project_id=source.project_id,
        tenant_id=source.tenant_id,
        project_branch_id=None,
    )
    values[name_column] = copy_name(kind, str(getattr(source, name_column)), identifier)
    actor = uuid.UUID(user.user_id) if user.principal_kind == "user" else None
    fields = model_for(kind).model_fields
    for field in ("created_by", "updated_by", "owner_id"):
        if field in fields:
            values[field] = actor
    return values


def record_copy(
    session: Session, kind: AssetKind, source: Any, target: Any, user: AuthUser, job_id: uuid.UUID
) -> None:
    actor = uuid.UUID(user.user_id) if user.principal_kind == "user" else None
    publish_asset_created(
        session,
        asset_kind=kind,
        asset_id=target.id,
        project_id=target.project_id,
        tenant_id=target.tenant_id,
        actor_id=actor,
        payload={"copied_from_id": str(source.id), "transfer_id": str(job_id)},
    )
    edge_id = uuid.uuid4()
    with copy_input_scope(session, target.project_id, user, "asset_edge", edge_id):
        record_edge(
            session,
            edge_id=edge_id,
            upstream_kind=kind,
            upstream_id=source.id,
            downstream_kind=kind,
            downstream_id=target.id,
            edge_type="derived_from",
            tenant_id=target.tenant_id,
            created_by=actor,
            edge_metadata={
                "operation": "copy",
                "transfer_id": str(job_id),
                "source_name": str(getattr(source, get_kind(kind).name_column)),
                "source_updated_at": source.updated_at.isoformat(),
            },
            emitter=EmitterEnvelope(
                emitter_kind="user_direct" if actor else "system",
                user_id=actor,
                extra={"principal_kind": user.principal_kind, "principal_id": user.user_id},
            ),
        )


def clone_configuration(
    session: Session,
    project_id: uuid.UUID,
    source_id: uuid.UUID,
    kind: AssetKind,
    user: AuthUser,
    job_id: uuid.UUID,
    checkpoint: Callable[[], None],
) -> tuple[Any, frozenset[uuid.UUID]]:
    source = source_or_404(session, project_id, user, ItemRef(kind.value, source_id), copy=True)
    captured = evidence(session, project_id, ItemRef(kind.value, source_id), export=False)
    checkpoint()
    assert_transfer_format(ItemRef(kind.value, source_id), source, copy=True)
    values = _new_values(kind, source, user)
    if kind == AssetKind.WORKFLOW_AUTOMATION:
        with copy_input_scope(session, project_id, user, kind.value, values["id"]):
            target = _copy_pipeline(session, source, values, user, checkpoint)
    else:
        target = model_for(kind)(**values)
        with copy_input_scope(session, project_id, user, kind.value, values["id"]):
            session.add(target)
            session.flush()
            if kind == AssetKind.TRANSFORM:
                _copy_transform_tests(session, source, target, user, checkpoint)
            elif kind == AssetKind.MODEL:
                from backend.modules.library.transfers.copy_model import copy_model_source

                copy_model_source(session, source, target, user, checkpoint)
    record_copy(session, kind, source, target, user, job_id)
    return target, captured


def _copy_transform_tests(
    session: Session, source: Any, target: Any, user: AuthUser, checkpoint: Callable[[], None]
) -> None:
    from backend.models.transforms.tests import TransformTest

    actor = uuid.UUID(user.user_id) if user.principal_kind == "user" else None
    rows = session.exec(
        select(TransformTest)
        .where(TransformTest.transform_id == source.id)
        .order_by(col(TransformTest.id))
        .execution_options(stream_results=True, yield_per=100)
    )
    try:
        for test in rows:
            checkpoint()
            session.add(
                TransformTest(
                    tenant_id=target.tenant_id,
                    transform_id=target.id,
                    name=test.name,
                    description=test.description,
                    fixture_inputs=deepcopy(test.fixture_inputs),
                    expected_output=deepcopy(test.expected_output),
                    created_by=actor,
                )
            )
            session.flush()
    finally:
        rows.close()


def _copy_pipeline(
    session: Session,
    source: Any,
    values: dict[str, Any],
    user: AuthUser,
    checkpoint: Callable[[], None],
) -> Any:
    from backend.models.pipelines import ManagedPipelineDefinitionCreate
    from backend.models.projects.projects import Project
    from backend.modules.managed_pipelines import create_pipeline_definition
    from backend.modules.managed_pipelines.definitions.state import (
        definition_to_parts,
        rows_to_node_specs,
        rows_to_trigger_specs,
    )
    from backend.modules.managed_pipelines.nodes.types import STEP_OUTPUT_FOLDER_KEY

    nodes, triggers = definition_to_parts(session, source)
    node_specs = rows_to_node_specs(nodes)
    trigger_specs = rows_to_trigger_specs(triggers)
    # Trigger secrets are persisted in dedicated columns; the copied schedules
    # are disabled and get fresh secrets when explicitly configured/enabled.
    for trigger in trigger_specs:
        trigger.enabled, trigger.next_fire_at = False, None
    # Like the pipeline's own output folder, a step's folder is not copied: the
    # copy's outputs land beside the copy until someone chooses otherwise.
    for node in node_specs:
        checkpoint()
        node.config = deepcopy(node.config)
        node.config.pop(STEP_OUTPUT_FOLDER_KEY, None)
    body = ManagedPipelineDefinitionCreate(
        project_id=source.project_id,
        name=values["name"],
        description=values["description"],
        triggers_enabled=False,
        workspace_kind=source.workspace_kind,
        owner_id=values.get("owner_id"),
        retry_policy=values["retry_policy"],
        freshness_policy=values["freshness_policy"],
        test_scenarios=values["test_scenarios"],
        nodes=node_specs,
        triggers=trigger_specs,
    )
    project = session.get(Project, source.project_id)
    if project is None:
        raise HTTPException(404, "Project not found")
    actor = uuid.UUID(user.user_id) if user.principal_kind == "user" else None
    return create_pipeline_definition(
        session, project=project, body=body, actor_id=actor, definition_id=values["id"]
    )
