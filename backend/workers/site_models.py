"""Branch-routed site-model archive validation worker."""

from __future__ import annotations

import logging
import uuid

import dramatiq

import backend.workers.runtime as _runtime

logger = logging.getLogger(__name__)


@dramatiq.actor(queue_name="background", max_retries=0, time_limit=3_600_000)
def validate_site_model(model_id: str, project_branch_id: str | None = None) -> None:
    from backend.core.ontology.branch_scope import selected_branch_scope
    from backend.core.project_branches.runtime import resolve_project_branch_argument

    try:
        parsed_model_id = uuid.UUID(model_id)
        parsed_branch_id = resolve_project_branch_argument(project_branch_id)
    except (TypeError, ValueError):
        logger.warning("Site-model validation rejected invalid model or branch id")
        return
    with selected_branch_scope(parsed_branch_id):
        with _runtime.get_session() as session:
            from backend.modules.ontology.geo.site_models import execute_site_model_validation

            execute_site_model_validation(session, model_id=parsed_model_id)
            session.commit()


__all__ = ["validate_site_model"]
