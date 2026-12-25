"""A pipeline may use a connection only when its owner may use that connection."""

from __future__ import annotations

import uuid
from collections.abc import Sequence

from fastapi import HTTPException
from sqlmodel import Session, col, select

from backend.core.connectors.security.accounts import require_credential_release
from backend.core.connectors.security.policy import enforce_tenant_connector_policy
from backend.core.ontology.branch_scope import current_project_branch_id
from backend.models.connectors.accounts import ConnectorAccount
from backend.models.connectors.configs import ConnectorConfig
from backend.models.pipelines import ManagedPipelineNodeSpec, ManagedPipelineNodeType
from backend.models.project_branches import ProjectBranchChange
from backend.models.projects.projects import Project
from backend.modules.managed_pipelines.errors import (
    ManagedPipelinePermissionError,
    ManagedPipelineValidationError,
)


def require_owner_can_use_connections(
    session: Session,
    *,
    project: Project,
    nodes: Sequence[ManagedPipelineNodeSpec],
    owner_id: uuid.UUID | None,
) -> None:
    """Refuse a save whose enabled connector steps use a connection the owner cannot read.

    Runs act on the owner's authority, so a pipeline that saved here would
    otherwise fail on every run. The grant check that releases credentials to
    a sync decides it, without decrypting anything. Connections are resolved by
    project and tenant alone, never by what the caller happens to see.
    """
    connectors = _step_connectors(session, project=project, nodes=nodes)
    if not connectors:
        return
    actor_id = owner_id or project.owner_id
    own_keys = [connector for connector in connectors if connector.account_id is None]
    try:
        if own_keys:
            # A key saved on the connection itself answers to tenant policy only.
            enforce_tenant_connector_policy(
                session,
                project.tenant_id,
                audience="projects",
                actions=["read"],
                background=actor_id is None,
            )
        for connector in connectors:
            if connector.account_id is not None and not _awaiting_own_setup(
                session, connector, actor_id
            ):
                require_credential_release(session, connector, actor_id=actor_id, action="read")
    except HTTPException as exc:
        raise ManagedPipelinePermissionError(
            "This pipeline's owner cannot use a connection one of its steps syncs: "
            f"{exc.detail} Ask the connection's owner to share it, or have someone who "
            "can use it own the pipeline."
        ) from exc


def _awaiting_own_setup(
    session: Session, connector: ConnectorConfig, actor_id: uuid.UUID | None
) -> bool:
    """Whether the owner still has to finish setting up this connection of theirs.

    It holds no working credentials yet. Its pipeline can be saved around it,
    and every sync checks the finished connection before it runs.
    """
    account = session.get(ConnectorAccount, connector.account_id)
    return (
        account is not None
        and account.status == "configuring"
        and account.tenant_id == connector.tenant_id
        and actor_id is not None
        and account.owner_user_id == actor_id
    )


def require_personal_logins_changed_by_owner(
    session: Session,
    *,
    project: Project,
    nodes: Sequence[ManagedPipelineNodeSpec],
    changed_by: uuid.UUID | None,
) -> None:
    """Refuse a change by anyone but its owner to a pipeline that syncs a personal login.

    A personal login runs its owner's own pipelines with nobody watching
    (``runs_unattended_for``). Without this, an administrator could put
    somebody's personal connection into a pipeline, name them its owner, and
    schedule it, and the login would run for work its owner never set up.
    """
    if changed_by is None:
        return
    for connector in _step_connectors(session, project=project, nodes=nodes):
        if connector.account_id is None:
            continue
        account = session.get(ConnectorAccount, connector.account_id)
        if (
            account is not None
            and account.audience == "personal"
            and account.owner_user_id != changed_by
        ):
            raise ManagedPipelinePermissionError(
                f"This pipeline syncs {connector.display_name} through somebody's personal "
                "login. Only that login's owner can change it, or they can share the login "
                "with this project."
            )


def _step_connectors(
    session: Session, *, project: Project, nodes: Sequence[ManagedPipelineNodeSpec]
) -> list[ConnectorConfig]:
    """The connections the enabled connector steps sync, all in ``project``."""
    connector_ids = _connector_ids(nodes)
    if not connector_ids:
        return []
    branch_id = current_project_branch_id()
    if branch_id is not None:
        working_ids = dict(
            session.exec(
                select(ProjectBranchChange.logical_resource_id, ProjectBranchChange.resource_id)
                .where(ProjectBranchChange.branch_id == branch_id)
                .where(ProjectBranchChange.project_id == project.id)
                .where(col(ProjectBranchChange.tenant_id).is_not_distinct_from(project.tenant_id))
                .where(ProjectBranchChange.resource_kind == "connector")
                .where(col(ProjectBranchChange.logical_resource_id).in_(connector_ids))
                .execution_options(include_all_project_branches=True)
            ).all()
        )
        connector_ids = [working_ids.get(identifier, identifier) for identifier in connector_ids]
    connectors = list(
        session.exec(
            select(ConnectorConfig)
            .where(col(ConnectorConfig.id).in_(connector_ids))
            .where(ConnectorConfig.project_id == project.id)
            .where(col(ConnectorConfig.tenant_id).is_not_distinct_from(project.tenant_id))
        ).all()
    )
    missing = set(connector_ids) - {connector.id for connector in connectors}
    if missing:
        raise ManagedPipelineValidationError("connector_id references a missing connector")
    return connectors


def _connector_ids(nodes: Sequence[ManagedPipelineNodeSpec]) -> list[uuid.UUID]:
    ids: list[uuid.UUID] = []
    for node in nodes:
        if not node.enabled or node.node_type != ManagedPipelineNodeType.CONNECTOR_SYNC.value:
            continue
        try:
            connector_id = uuid.UUID(str((node.config or {}).get("connector_id")))
        except ValueError:
            continue
        if connector_id not in ids:
            ids.append(connector_id)
    return ids
