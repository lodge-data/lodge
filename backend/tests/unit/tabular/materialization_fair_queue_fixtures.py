"""Queue fixtures shared by the materialization fair-turn tests."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta

from sqlmodel import Session

from backend.models.base import utcnow
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.models.tenants.tenants import Tenant


def fair_project(session: Session, tenant_id: uuid.UUID, owner_id: uuid.UUID) -> Project:
    # Metering refuses a tenant it cannot find, and a run metering would refuse
    # never holds the turn, so every fixture tenant is a real active tenant.
    if session.get(Tenant, tenant_id) is None:
        session.add(
            Tenant(
                id=tenant_id,
                name=f"Fair queue {tenant_id.hex[:12]}",
                slug=f"fair-{tenant_id.hex[:12]}",
            )
        )
    project = Project(
        id=uuid.uuid4(),
        tenant_id=tenant_id,
        name=f"Fair queue {uuid.uuid4().hex[:6]}",
        description="fair queue fixture",
        owner_id=owner_id,
    )
    session.add(project)
    session.commit()
    return project


def fair_queued_run(
    session: Session,
    project: Project,
    *,
    created_at: datetime,
    offer_live: bool = True,
    status: str = "queued",
    first_claimed_at: datetime | None = None,
) -> TabularOntologyMaterializationRun:
    table = DataTable(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Fair queue table",
        pg_table_name=f"dt_{uuid.uuid4().hex}",
        columns=[{"name": "key", "type": "TEXT"}],
    )
    mapping = TabularOntologyMapping(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        version=1,
        status="active",
        name="Fair queue mapping",
        schema_fingerprint="fixture",
        mapping_config={"entity_type": "thing", "identity_columns": ["key"]},
    )
    now = utcnow()
    run = TabularOntologyMaterializationRun(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        mapping_id=mapping.id,
        schema_fingerprint="fixture",
        status=status,
        started_at=created_at,
        created_at=created_at,
        first_claimed_at=first_claimed_at,
        dispatch_expires_at=now + timedelta(minutes=2)
        if offer_live
        else now - timedelta(minutes=1),
        last_dispatched_at=now,
    )
    session.add(table)
    session.add(mapping)
    session.add(run)
    session.commit()
    return run
