"""Shared harness for public write routes driven against Main records on a branch.

Each ``BranchWriteCase`` seeds one Main-owned record, names the request that
writes it, and states how to prove Main kept its value. The driving test runs
every case on a fresh branch twice (first edit forks, second edit reuses the
fork) and refuses any 5xx.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

import pytest
from sqlmodel import Session

from backend.core.ontology.registry.core import create_entity
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.ontology.projection.contract import ProjectionEnvelope, start_projection_run

Seed = Callable[[Session, Project, User], dict[str, Any]]
#: (seed context, attempt number starting at 1) -> (method, url, json body)
Request = Callable[[dict[str, Any], int], tuple[str, str, dict[str, Any] | None]]
MainCheck = Callable[[Session, dict[str, Any]], None]


@dataclass(frozen=True)
class BranchWriteCase:
    """One public write route exercised against a Main-owned record."""

    route: str
    seed: Seed
    request: Request
    verify_main: MainCheck
    #: Status codes a successful branch write may answer.
    ok_statuses: tuple[int, ...] = (200, 201)
    #: Status codes the second attempt may answer, when they differ from the
    #: first: deleting a record twice finds it gone (404) once the branch removed it.
    repeat_statuses: tuple[int, ...] | None = None
    #: Set for a route that is Main-only by design: the branch write must be
    #: refused with this 4xx and a detail naming the reason, never a 500.
    main_only_status: int | None = None
    #: Stubs a route's out-of-process side effect (a worker dispatch) for the test.
    prepare: Callable[[pytest.MonkeyPatch], None] | None = None


def new_branch(session: Session, project: Project) -> ProjectBranch:
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=f"fix-{uuid.uuid4().hex[:8]}",
        clock_at=datetime.now(timezone.utc),
    )
    session.add(branch)
    session.commit()
    session.refresh(branch)
    return branch


def projection_envelope(session: Session, project: Project) -> ProjectionEnvelope:
    return start_projection_run(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind=AssetKind.DATATABLE,
        source_asset_id=project.id,
        source_locator={"row_key": uuid.uuid4().hex, "identity": {"id": "seed"}},
        trigger_kind="api_test",
        projector_id="api_entity_projector",
        write_scope=f"api:{project.id}",
        stage_statuses={"entity_projection": {"status": "running"}},
    )[1]


def main_entity(
    session: Session,
    project: Project,
    *,
    name: str,
    entity_type: str = "person",
    properties: dict[str, Any] | None = None,
) -> Entity:
    entity = create_entity(
        session,
        project.id,
        entity_type,
        name,
        dict(properties or {}),
        projection_envelope=projection_envelope(session, project),
    )
    session.commit()
    session.refresh(entity)
    return entity


def main_row(session: Session, model: type, row_id: uuid.UUID) -> Any:
    """The Main-owned row with this id, read without the branch overlay."""

    session.expire_all()
    row = session.get(model, row_id)
    assert row is not None, f"Main {model.__name__} {row_id} disappeared"
    assert row.project_branch_id is None, f"Main {model.__name__} was relabelled to a branch"
    return row
