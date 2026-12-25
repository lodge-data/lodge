"""Apply dated alias overrides under the initiating person's input authority."""

from __future__ import annotations

import uuid
from collections import defaultdict
from contextlib import nullcontext

from sqlalchemy import text
from sqlmodel import Session

from backend.core.middleware.principal_context import get_access_principal, in_http_request
from backend.modules.permissions.data_access.grant_inputs import grant_input_writer


def update_profile_aliases(
    session: Session, entity_ids: list[uuid.UUID], actor_id: uuid.UUID | None, same_branch: str
) -> None:
    principal = get_access_principal()
    if (
        actor_id is None
        and in_http_request()
        and principal is not None
        and principal.kind == "user"
    ):
        actor_id = uuid.UUID(principal.principal_id)
    projects: dict[uuid.UUID, list[uuid.UUID]] = defaultdict(list)
    for project, identifier in session.execute(
        text("SELECT project_id,id FROM entities WHERE id=ANY(:ids)"), {"ids": entity_ids}
    ):
        projects[project].append(identifier)
    for project, identifiers in projects.items():
        admission = (
            grant_input_writer(session, project, actor_id, kind="entity", target_ids=identifiers)
            if actor_id is not None
            else nullcontext()
        )
        with admission:
            params = {"entity_ids": identifiers}
            session.execute(
                text(
                    f"""
                    UPDATE entities AS e
                    SET aliases = aliases.value,
                        updated_at = clock_timestamp()
                    FROM entity_profiles AS ep
                    CROSS JOIN LATERAL (
                      SELECT COALESCE(array_agg(value ORDER BY ordinality), '{{}}'::text[]) AS value
                      FROM jsonb_array_elements_text(ep.user_overrides->'aliases')
                        WITH ORDINALITY AS items(value, ordinality)
                    ) aliases
                    WHERE ep.entity_id = e.id
                      AND ep.tenant_id IS NOT DISTINCT FROM e.tenant_id
                      AND ep.project_id = e.project_id
                      AND {same_branch}
                      AND e.id = ANY(CAST(:entity_ids AS uuid[]))
                      AND jsonb_typeof(ep.user_overrides->'aliases') = 'array'
                      AND e.aliases IS DISTINCT FROM aliases.value::varchar[]
                    """
                ),
                params,
            )
