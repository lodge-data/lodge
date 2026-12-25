"""Type-proposal routes: frequent unbound surfaces PROPOSED as new vocabulary,
and the one-click promote-and-bind action."""

from __future__ import annotations

import logging
import uuid

import sqlalchemy as sa
from fastapi import Depends, HTTPException, Query
from sqlmodel import col

from backend.api.admin_ontology.raw_observations.base import router
from backend.api.admin_ontology.raw_observations.models import (
    RawObservationGroupRef,
    TypeProposal,
    TypeProposalApprove,
    TypeProposalApproveResponse,
    TypeProposalList,
)
from backend.api.admin_ontology.raw_observations.queries import (
    RELATIONSHIP_OBSERVATION_KINDS,
    UNBOUND_TYPE_KINDS,
    _record_vocabulary_decision,
    _resolve_group,
    _tenant_scoped_observations,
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
    RESOLUTION_UNRESOLVED,
    OntologyRawObservation,
)

logger = logging.getLogger(__name__)

# Thresholds are generic counts (learned-first: no per-domain rules, and
# counts are counts - never confidence scores in the UI).
PROPOSAL_MIN_OBSERVATIONS = 5
PROPOSAL_MIN_DOCUMENTS = 2
_PROPOSAL_KINDS = ("entity_type", "relationship_type", "relation_predicate_unresolved")


@router.get("/type-proposals", response_model=TypeProposalList)
def list_type_proposals(
    project_id: uuid.UUID = Query(...),
    min_observations: int = Query(default=PROPOSAL_MIN_OBSERVATIONS, ge=1),
    min_documents: int = Query(default=PROPOSAL_MIN_DOCUMENTS, ge=1),
    user: AuthUser = Depends(get_current_user),
) -> TypeProposalList:
    """Unbound surfaces frequent enough to PROPOSE as new vocabulary.

    Proposals are a QUERY, not a table: dismiss already suppresses a group
    permanently, so there is no proposal state to drift. The operator always
    clicks; nothing auto-creates."""

    with get_session() as session:
        verify_project_capability(
            session, project_id, user, required_capability="ontology.schema.read"
        )
        project = verify_project_access(session, project_id, user)
        stmt = (
            sa.select(
                col(OntologyRawObservation.observation_kind),
                col(OntologyRawObservation.normalized_name),
                sa.func.max(col(OntologyRawObservation.raw_name)).label("display_name"),
                sa.func.count().label("observation_count"),
                sa.func.count(sa.distinct(col(OntologyRawObservation.source_asset_id))).label(
                    "document_count"
                ),
            )
            .where(col(OntologyRawObservation.project_id) == project.id)
            .where(col(OntologyRawObservation.observation_kind).in_(_PROPOSAL_KINDS))
            .where(col(OntologyRawObservation.resolution_status) == RESOLUTION_UNRESOLVED)
            .group_by(
                col(OntologyRawObservation.observation_kind),
                col(OntologyRawObservation.normalized_name),
            )
            .having(sa.func.count() >= min_observations)
            .having(
                sa.func.count(sa.distinct(col(OntologyRawObservation.source_asset_id)))
                >= min_documents
            )
            .order_by(sa.func.count().desc())
            .limit(100)
        )
        tenant_col = col(OntologyRawObservation.tenant_id)
        if project.tenant_id is None:
            stmt = stmt.where(tenant_col.is_(None))
        else:
            stmt = stmt.where(sa.or_(tenant_col == project.tenant_id, tenant_col.is_(None)))
        rows = session.execute(stmt).all()
        proposals = []
        for row in rows:
            samples = session.scalars(
                _tenant_scoped_observations(project)
                .where(col(OntologyRawObservation.observation_kind) == row.observation_kind)
                .where(col(OntologyRawObservation.normalized_name) == row.normalized_name)
                .where(col(OntologyRawObservation.context).is_not(None))
                .limit(2)
            ).all()
            proposals.append(
                TypeProposal(
                    observation_kind=row.observation_kind,
                    normalized_name=row.normalized_name,
                    display_name=str(row.display_name or row.normalized_name),
                    observation_count=int(row.observation_count),
                    document_count=int(row.document_count),
                    sample_contexts=[str(s.context or "")[:300] for s in samples],
                )
            )
        return TypeProposalList(proposals=proposals)


@router.post("/type-proposals/approve", response_model=TypeProposalApproveResponse)
def approve_type_proposal(
    body: TypeProposalApprove,
    user: AuthUser = Depends(get_current_user),
) -> TypeProposalApproveResponse:
    """One click: create the type/predicate, learn the surface as an alias,
    bind the group, and recover parked edges - all server-side."""

    from backend.modules.ontology import create_relationship_type, create_type_definition
    from backend.modules.ontology.vocabulary_resolution.alias_learning import (
        learn_alias_for_bind,
    )
    from backend.modules.ontology.vocabulary_resolution.rebind_sweep import (
        run_rebind_sweep,
    )

    if body.observation_kind not in UNBOUND_TYPE_KINDS:
        raise HTTPException(
            status_code=422,
            detail=f"unknown observation_kind {body.observation_kind!r}",
        )
    with get_session() as session:
        # Two authorities, chosen by the same predicate the write below uses: a
        # relationship-side approval mints a relationship type, everything else
        # mints an entity type, and those have carried separate capabilities
        # since the type CRUD was split. The literal is named in each branch
        # rather than computed into one call, so both stay checkable against the
        # catalog and the population lock can still resolve who this route
        # admits instead of recording a computed requirement.
        relationship_side = body.observation_kind in RELATIONSHIP_OBSERVATION_KINDS
        if relationship_side:
            verify_project_capability(
                session,
                body.project_id,
                user,
                required_capability="ontology.relationship_type.write",
            )
        else:
            verify_project_capability(
                session, body.project_id, user, required_capability="ontology.schema.write"
            )
        project = verify_project_access(session, body.project_id, user)
        from backend.modules.ontology.entity_types.service import (
            DuplicateNameError,
            InvalidPropertyError,
        )

        try:
            if relationship_side:
                create_relationship_type(
                    session,
                    tenant_id=project.tenant_id,
                    project_id=project.id,
                    name=body.name,
                    display_name=body.display_name,
                    from_entity_type="*",
                    to_entity_type="*",
                    cardinality="many_to_many",
                    description=body.description
                    or f"Promoted from extraction surface {body.normalized_name!r}.",
                    created_by=getattr(user, "id", None),
                )
                values: dict[str, object] = {
                    "canonical_target_kind": "relationship_type",
                    "canonical_relationship_type": body.name,
                }
                canonical_kind = "relationship_type"
            else:
                create_type_definition(
                    session,
                    tenant_id=project.tenant_id,
                    project_id=project.id,
                    name=body.name,
                    display_name=body.display_name,
                    description=body.description
                    or f"Promoted from extraction surface {body.normalized_name!r}.",
                    created_by=getattr(user, "id", None),
                )
                values = {
                    "canonical_target_kind": "entity_type",
                    "canonical_entity_type": body.name,
                }
                canonical_kind = "entity_type"
        except DuplicateNameError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except (InvalidPropertyError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        ref = RawObservationGroupRef(
            project_id=body.project_id,
            observation_kind=body.observation_kind,
            normalized_name=body.normalized_name,
        )
        _record_vocabulary_decision(
            session,
            project=project,
            ref=ref,
            decision="promote",
            canonical_kind=canonical_kind,
            canonical_name=body.name,
            decided_by=getattr(user, "id", None),
        )
        learn_alias_for_bind(
            session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            observation_kind=body.observation_kind,
            surface=body.normalized_name,
            canonical_name=body.name,
        )
        bound = _resolve_group(session, project=project, ref=ref, values=values)
        from backend.modules.ontology.vocabulary_resolution.rebind_sweep import (
            RebindSweepReport,
        )

        try:
            with session.begin_nested():
                sweep = run_rebind_sweep(
                    session, tenant_id=project.tenant_id, project_id=project.id
                )
        except Exception as exc:  # noqa: BLE001 - surfaced on the response, never swallowed
            logger.exception("rebind sweep failed after promote")
            sweep = RebindSweepReport(notes=[f"sweep failed: {exc}"])
        record_event(
            session=session,
            event_type="admin.ontology_type_proposal.approve",
            actor=user,
            target_type="ontology_raw_observation_group",
            target_id=f"{body.observation_kind}:{body.normalized_name}",
            details={
                "project_id": str(body.project_id),
                "name": body.name,
                "bound": bound,
                "rebind_sweep": sweep.as_dict(),
            },
        )
        session.commit()
        return TypeProposalApproveResponse(
            created=True, bound=bound, recovered_edges=sweep.edges_created
        )
