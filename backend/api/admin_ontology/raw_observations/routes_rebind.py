"""Manual rebind-sweep route: recovers parked relation drops into edges."""

from __future__ import annotations

from fastapi import Depends

from backend.api.admin_ontology.raw_observations.base import router
from backend.api.admin_ontology.raw_observations.models import (
    RebindSweepRequest,
    RebindSweepResponse,
)
from backend.api.auth import get_current_user
from backend.api.deps import get_session, verify_project_access, verify_project_capability
from backend.core.auth.base import AuthUser
from backend.core.ops.audit_log import record_event


@router.post("/raw-observations/rebind-sweep", response_model=RebindSweepResponse)
def rebind_sweep_endpoint(
    body: RebindSweepRequest,
    user: AuthUser = Depends(get_current_user),
) -> RebindSweepResponse:
    """Recover parked relation drops into edges with zero LLM spend (manual
    "Recover parked items"; bind/approve also run it inline)."""

    from backend.modules.ontology.vocabulary_resolution.rebind_sweep import (
        run_rebind_sweep,
    )

    with get_session() as session:
        verify_project_capability(
            session, body.project_id, user, required_capability="ontology.build.write"
        )
        project = verify_project_access(session, body.project_id, user)
        report = run_rebind_sweep(session, tenant_id=project.tenant_id, project_id=project.id)
        record_event(
            session=session,
            event_type="admin.ontology_raw_observation.rebind_sweep",
            actor=user,
            target_type="project",
            target_id=str(project.id),
            details=report.as_dict(),
        )
        session.commit()
        return RebindSweepResponse(
            **{key: value for key, value in report.as_dict().items() if key != "notes"}
        )
