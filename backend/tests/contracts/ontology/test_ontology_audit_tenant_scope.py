"""An operator audit must not change the next unit of work's tenant scope."""

import uuid

import pytest
from sqlmodel import Session

from backend.core.middleware.tenant_context import get_tenant_id, tenant_scope
from backend.models.projects.projects import Project
from backend.modules.ontology.e2e_path_audit import audit


@pytest.mark.parametrize("ambient_tenant", [None, uuid.UUID(int=42)])
@pytest.mark.parametrize("fail", [False, True])
def test_audit_restores_caller_tenant(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
    ambient_tenant: uuid.UUID | None,
    fail: bool,
) -> None:
    def collect(session: Session, **kwargs):
        assert session is db_session
        assert kwargs["project"].id == project.id
        assert get_tenant_id() == project.tenant_id
        if fail:
            raise RuntimeError("audit query failed")
        return {"gate_status": "pass"}

    monkeypatch.setattr(audit, "_collect_project_audit", collect)
    with tenant_scope(ambient_tenant):
        if fail:
            with pytest.raises(RuntimeError, match="audit query failed"):
                audit.collect_ontology_e2e_path_audit(
                    db_session, project_id=project.id, read_only=False
                )
        else:
            assert audit.collect_ontology_e2e_path_audit(
                db_session, project_id=project.id, read_only=False
            ) == {"gate_status": "pass"}
        assert get_tenant_id() == ambient_tenant
