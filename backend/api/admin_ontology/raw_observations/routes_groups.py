"""List, bind, and dismiss routes over unbound-type triage groups."""

from __future__ import annotations

import logging
import uuid
from typing import Optional

import sqlalchemy as sa
from fastapi import Depends, HTTPException, Query
from sqlmodel import col

from backend.api.admin_ontology.raw_observations.base import router
from backend.api.admin_ontology.raw_observations.models import (
    RawObservationBind,
    RawObservationGroup,
    RawObservationGroupList,
    RawObservationGroupRef,
    RawObservationGroupUpdate,
)
from backend.api.admin_ontology.raw_observations.queries import (
    DISMISSED_TARGET_KIND,
    RELATIONSHIP_OBSERVATION_KINDS,
    _base_filters,
    _group_samples,
    _record_vocabulary_decision,
    _resolve_group,
)
from backend.api.auth import get_current_user
from backend.api.deps import (
    get_session,
    verify_project_access,
    verify_project_capability,
)
from backend.core.auth.base import AuthUser
from backend.core.ops.audit_log import record_event
from backend.models.knowledge.ontology_resolution_observations import (
    RESOLUTION_RESOLVED,
    RESOLUTION_UNRESOLVED,
    OntologyRawObservation,
)

logger = logging.getLogger(__name__)


@router.get("/raw-observations", response_model=RawObservationGroupList)
def list_raw_observation_groups(
    project_id: uuid.UUID = Query(...),
    observation_kind: Optional[list[str]] = Query(default=None),
    status: str = Query(default=RESOLUTION_UNRESOLVED),
    limit: int = Query(default=50, ge=1, le=200),
    user: AuthUser = Depends(get_current_user),
) -> RawObservationGroupList:
    """Triage groups over raw observations, largest group first.

    ``observation_kind`` may repeat to select several kinds; omitting it
    returns every kind (including the parse-failure payload queues).
    """

    if status not in (RESOLUTION_UNRESOLVED, RESOLUTION_RESOLVED):
        raise HTTPException(status_code=422, detail="status must be unresolved or resolved")
    with get_session() as session:
        # Two reads, because the response is two things. The triage queue itself
        # is build state, but each group carries up to three 500-character
        # excerpts of the source documents it was observed in, and that is
        # ontology content by any honest reading. Requiring both keeps
        # ontology.build.read meaning what its catalog entry says -- queue depth
        # and pipeline state, not the text behind them.
        verify_project_capability(
            session, project_id, user, required_capability="ontology.build.read"
        )
        verify_project_capability(
            session, project_id, user, required_capability="ontology.data.read"
        )
        project = verify_project_access(session, project_id, user)
        stmt = (
            sa.select(
                col(OntologyRawObservation.observation_kind),
                col(OntologyRawObservation.normalized_name),
                sa.func.count().label("count"),
                sa.func.min(col(OntologyRawObservation.created_at)).label("first_seen"),
                sa.func.max(col(OntologyRawObservation.created_at)).label("last_seen"),
                sa.func.max(col(OntologyRawObservation.raw_name)).label("display_name"),
            )
            .where(col(OntologyRawObservation.resolution_status) == status)
            .group_by(
                col(OntologyRawObservation.observation_kind),
                col(OntologyRawObservation.normalized_name),
            )
            .order_by(
                sa.desc("count"),
                col(OntologyRawObservation.normalized_name),
                col(OntologyRawObservation.observation_kind),
            )
            .limit(limit + 1)
        )
        stmt = _base_filters(stmt, project=project)
        if observation_kind:
            stmt = stmt.where(col(OntologyRawObservation.observation_kind).in_(observation_kind))
        # Positional unpacking: ``count`` would collide with the Row tuple
        # method under attribute access.
        rows = [tuple(row) for row in session.execute(stmt).all()]
        truncated = len(rows) > limit
        rows = rows[:limit]
        samples = _group_samples(
            session,
            project=project,
            status=status,
            group_keys=[(kind, name) for kind, name, *_rest in rows],
        )
        groups = []
        for kind, name, count, first_seen, last_seen, display_name in rows:
            contexts, sources = samples.get((kind, name), ([], []))
            groups.append(
                RawObservationGroup(
                    observation_kind=kind,
                    normalized_name=name,
                    display_name=display_name,
                    count=int(count),
                    first_seen=first_seen,
                    last_seen=last_seen,
                    sample_contexts=contexts,
                    sample_source_asset_ids=sources,
                )
            )
        return RawObservationGroupList(groups=groups, truncated=truncated)


@router.post("/raw-observations/bind", response_model=RawObservationGroupUpdate)
def bind_raw_observation_group(
    body: RawObservationBind,
    user: AuthUser = Depends(get_current_user),
) -> RawObservationGroupUpdate:
    """Bind every unresolved row in the group to an existing canonical type."""

    from backend.modules.ontology.vocabulary_resolution.alias_learning import (
        canonical_target_exists,
        learn_alias_for_bind,
    )
    from backend.modules.ontology.vocabulary_resolution.rebind_sweep import (
        run_rebind_sweep,
    )

    with get_session() as session:
        verify_project_capability(
            session, body.project_id, user, required_capability="ontology.schema.write"
        )
        project = verify_project_access(session, body.project_id, user)
        if not canonical_target_exists(
            session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            observation_kind=body.observation_kind,
            canonical_name=body.canonical_name,
        ):
            raise HTTPException(
                status_code=404,
                detail=f"canonical target {body.canonical_name!r} does not exist",
            )
        if body.observation_kind in RELATIONSHIP_OBSERVATION_KINDS:
            values: dict[str, object] = {
                "canonical_target_kind": "relationship_type",
                "canonical_relationship_type": body.canonical_name,
            }
            canonical_kind = "relationship_type"
        else:
            values = {
                "canonical_target_kind": "entity_type",
                "canonical_entity_type": body.canonical_name,
            }
            canonical_kind = "entity_type"
        _record_vocabulary_decision(
            session,
            project=project,
            ref=body,
            decision="bind",
            canonical_kind=canonical_kind,
            canonical_name=body.canonical_name,
            decided_by=getattr(user, "id", None),
        )
        # The operator's bind IS the alias authorization: the next extraction
        # binds this surface without triage.
        alias_learned = learn_alias_for_bind(
            session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            observation_kind=body.observation_kind,
            surface=body.normalized_name,
            canonical_name=body.canonical_name,
        )
        updated = _resolve_group(session, project=project, ref=body, values=values)
        # Close the loop: parked relation drops the new alias can now bind
        # become edges immediately, zero LLM spend. Isolated in a savepoint: a
        # recovery edge case must never sink the operator's bind itself.
        from backend.modules.ontology.vocabulary_resolution.rebind_sweep import (
            RebindSweepReport,
        )

        try:
            with session.begin_nested():
                sweep = run_rebind_sweep(
                    session, tenant_id=project.tenant_id, project_id=project.id
                )
        except Exception as exc:  # noqa: BLE001 - surfaced on the response, never swallowed
            logger.exception("rebind sweep failed after bind")
            sweep = RebindSweepReport(notes=[f"sweep failed: {exc}"])
        record_event(
            session=session,
            event_type="admin.ontology_raw_observation.bind",
            actor=user,
            target_type="ontology_raw_observation_group",
            target_id=f"{body.observation_kind}:{body.normalized_name}",
            details={
                "project_id": str(body.project_id),
                "canonical_name": body.canonical_name,
                "updated": updated,
                "alias_learned": alias_learned,
                "rebind_sweep": sweep.as_dict(),
            },
        )
        session.commit()
        return RawObservationGroupUpdate(
            updated=updated,
            alias_learned=alias_learned,
            recovered_edges=sweep.edges_created,
        )


@router.post("/raw-observations/dismiss", response_model=RawObservationGroupUpdate)
def dismiss_raw_observation_group(
    body: RawObservationGroupRef,
    user: AuthUser = Depends(get_current_user),
) -> RawObservationGroupUpdate:
    """Resolve every unresolved row in the group as dismissed noise."""

    with get_session() as session:
        verify_project_capability(
            session, body.project_id, user, required_capability="ontology.build.write"
        )
        project = verify_project_access(session, body.project_id, user)
        _record_vocabulary_decision(
            session,
            project=project,
            ref=body,
            decision="dismiss",
            canonical_kind=None,
            canonical_name=None,
            decided_by=getattr(user, "id", None),
        )
        updated = _resolve_group(
            session,
            project=project,
            ref=body,
            values={"canonical_target_kind": DISMISSED_TARGET_KIND},
        )
        record_event(
            session=session,
            event_type="admin.ontology_raw_observation.dismiss",
            actor=user,
            target_type="ontology_raw_observation_group",
            target_id=f"{body.observation_kind}:{body.normalized_name}",
            details={"project_id": str(body.project_id), "updated": updated},
        )
        session.commit()
        return RawObservationGroupUpdate(updated=updated)
