"""Per-tenant extraction throughput knobs.

The batch config snapshot (create time) resolves the server-default knobs per
tenant: a tenant's override wins, else the global default. Explicit body
overrides always win, and no-session callers keep the global default.
"""

from __future__ import annotations

from sqlmodel import Session

from backend.api.admin_ontology.extraction_batches.schemas import (
    ExtractionBatchConfigInput,
    build_config_snapshot,
)
from backend.config import settings
from backend.core.settings.tenant_store import set_tenant_override
from backend.models.tenants.tenants import Tenant
from backend.modules.tenants.service import create_tenant


def _tenant(session: Session, slug: str) -> Tenant:
    tenant = create_tenant(session, name=f"Tenant {slug}", slug=slug)
    session.commit()
    return tenant


def test_global_default_without_override(db_session: Session) -> None:
    settings.extraction_default_concurrency = 4
    tenant = _tenant(db_session, "knob-default")
    snap = build_config_snapshot(None, db_session, tenant.id)
    assert snap["concurrency"] == 4


def test_tenant_override_wins(db_session: Session) -> None:
    settings.extraction_default_concurrency = 4
    tenant = _tenant(db_session, "knob-override")
    set_tenant_override(db_session, tenant.id, "extraction_default_concurrency", 10)
    snap = build_config_snapshot(None, db_session, tenant.id)
    assert snap["concurrency"] == 10
    # Isolation: another tenant still gets the global default.
    other = _tenant(db_session, "knob-other")
    assert build_config_snapshot(None, db_session, other.id)["concurrency"] == 4


def test_body_override_beats_tenant_and_global(db_session: Session) -> None:
    settings.extraction_default_concurrency = 4
    tenant = _tenant(db_session, "knob-body")
    set_tenant_override(db_session, tenant.id, "extraction_default_concurrency", 10)
    snap = build_config_snapshot(
        ExtractionBatchConfigInput(concurrency=7), db_session, tenant.id
    )
    assert snap["concurrency"] == 7


def test_no_session_uses_global(db_session: Session) -> None:
    settings.extraction_default_concurrency = 5
    snap = build_config_snapshot(None)
    assert snap["concurrency"] == 5
