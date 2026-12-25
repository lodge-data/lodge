"""Bind-property route: retroactively promotes a raw property key to a
canonical property definition across the whole corpus."""

from __future__ import annotations

import sqlalchemy as sa
from fastapi import Depends, HTTPException
from sqlmodel import col

from backend.api.admin_ontology.raw_observations.base import router
from backend.api.admin_ontology.raw_observations.models import (
    PropertyBind,
    PropertyBindResponse,
    RawObservationGroupRef,
)
from backend.api.admin_ontology.raw_observations.queries import (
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


@router.post("/raw-observations/bind-property", response_model=PropertyBindResponse)
def bind_property_group(
    body: PropertyBind,
    user: AuthUser = Depends(get_current_user),
) -> PropertyBindResponse:
    """Bind an unbound property KEY to a canonical definition and upgrade the
    whole corpus retroactively, zero LLM spend:

    - create (or reuse) the canonical definition, learning the raw key as an
      alias so FUTURE extractions bind it at persist time;
    - migrate the raw key to the canonical key on the target that carries the
      property (entities for entity_property, entity_relationships for
      relationship_property): the value moves verbatim, and where a canonical
      value already exists it wins and the redundant raw key is dropped from
      the display model (the typed sidecar keeps raw_text + provenance);
    - re-sync typed rows for the affected targets (values become filterable);
    - resolve the observation group + append the vocabulary decision.
    """

    if body.observation_kind not in ("entity_property", "relationship_property"):
        raise HTTPException(
            status_code=422,
            detail=f"unknown observation_kind {body.observation_kind!r}",
        )
    from backend.models.knowledge.entity_type_definitions import PROPERTY_TYPES
    from backend.models.knowledge.ontology_property_definitions import (
        OntologyPropertyDefinition,
    )
    from backend.modules.ontology.property_values.service import (
        sync_property_values_for_entity_ids,
        sync_property_values_for_relationship_ids,
    )
    from backend.modules.ontology.vocabulary_resolution.service import normalize_surface

    if body.value_type not in PROPERTY_TYPES:
        raise HTTPException(status_code=422, detail=f"unknown value_type {body.value_type!r}")
    canonical = body.canonical_name.strip()
    if not canonical:
        raise HTTPException(status_code=422, detail="canonical_name is required")
    raw_key = body.normalized_name.strip()
    with get_session() as session:
        verify_project_capability(
            session, body.project_id, user, required_capability="ontology.schema.write"
        )
        project = verify_project_access(session, body.project_id, user)
        definition = session.scalars(
            sa.select(OntologyPropertyDefinition)
            .where(col(OntologyPropertyDefinition.project_id) == project.id)
            .where(col(OntologyPropertyDefinition.name) == canonical)
        ).first()
        if definition is None:
            if not body.create_definition:
                raise HTTPException(
                    status_code=404,
                    detail=f"canonical property {canonical!r} does not exist",
                )
            definition = OntologyPropertyDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name=canonical,
                value_type=body.value_type,
                created_by=getattr(user, "id", None),
            )
            session.add(definition)
            session.flush()
        # Learn the raw key as an alias: future extractions bind it at
        # persist time (resolve_property_surface alias ring).
        normalized_key = normalize_surface(raw_key)
        aliases = [str(a) for a in (definition.aliases or [])]
        if (
            normalized_key
            and normalized_key != normalize_surface(definition.name)
            and all(normalize_surface(a) != normalized_key for a in aliases)
        ):
            definition.aliases = [*aliases, normalized_key]
            session.add(definition)

        # Retroactive JSONB key migration on the target that carries the
        # property: entity attributes live on entities.properties, relationship
        # qualifiers on entity_relationships.properties. Both are the display
        # model; the typed sidecar (which retains raw_text + provenance) is
        # re-derived below, so a colliding raw value superseded by an existing
        # canonical value is a display-key dedup, not data loss.
        target_table = (
            "entity_relationships"
            if body.observation_kind == "relationship_property"
            else "entities"
        )
        # Rows carrying only the raw key: rename it to the canonical key
        # (value moves verbatim).
        migrate = sa.text(
            f"""
            UPDATE {target_table}
            SET properties = ((properties::jsonb - :raw_key)
                || jsonb_build_object(:canonical, properties -> :raw_key))::json
            WHERE project_id = :project_id
              AND properties::jsonb ? :raw_key
              AND NOT (properties::jsonb ? :canonical)
            RETURNING id
            """
        )
        params = {
            "raw_key": raw_key,
            "canonical": canonical,
            "project_id": str(project.id),
        }
        migrated_ids = [row[0] for row in session.execute(migrate, params)]
        # Rows that already had a canonical value keep it (canonical wins);
        # drop only the now-redundant raw key.
        dedupe = sa.text(
            f"""
            UPDATE {target_table}
            SET properties = (properties::jsonb - :raw_key)::json
            WHERE project_id = :project_id
              AND properties::jsonb ? :raw_key
              AND properties::jsonb ? :canonical
            RETURNING id
            """
        )
        deduped_ids = [row[0] for row in session.execute(dedupe, params)]
        session.flush()
        affected = list({*migrated_ids, *deduped_ids})
        if body.observation_kind == "relationship_property":
            synced = sync_property_values_for_relationship_ids(
                session,
                tenant_id=project.tenant_id,
                project_id=project.id,
                relationship_ids=affected,
            )
        else:
            synced = sync_property_values_for_entity_ids(
                session,
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_ids=affected,
            )
        ref = RawObservationGroupRef(
            project_id=body.project_id,
            observation_kind=body.observation_kind,
            normalized_name=body.normalized_name,
        )
        _record_vocabulary_decision(
            session,
            project=project,
            ref=ref,
            decision="bind",
            canonical_kind="property",
            canonical_name=canonical,
            decided_by=getattr(user, "id", None),
        )
        resolved = _resolve_group(
            session,
            project=project,
            ref=ref,
            values={
                "canonical_target_kind": "property",
                "canonical_property_name": canonical,
            },
        )
        record_event(
            session=session,
            event_type="admin.ontology_raw_observation.bind_property",
            actor=user,
            target_type="ontology_raw_observation_group",
            target_id=f"{body.observation_kind}:{body.normalized_name}",
            details={
                "project_id": str(body.project_id),
                "canonical_name": canonical,
                "entities_migrated": len(affected),
                "observations_resolved": resolved,
            },
        )
        from backend.modules.asset_graph.assets.network_graph_projection import (
            enqueue_network_projection_recompute,
        )

        enqueue_network_projection_recompute(session, project=project, source="property_binding")
        session.commit()
        return PropertyBindResponse(
            observations_resolved=resolved,
            entities_migrated=len(affected),
            typed_rows_synced=synced,
        )
