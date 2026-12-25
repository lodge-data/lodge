"""Copy a template's hand-asserted records, links, dated values and citations.

Records and links are written through the registry as manual assertions, so in
the copy they are what they were in the template: facts a person asserted.
One projection run carries every copied record, one every link and one every
citation, so the copy reads as a few writes in the project's history.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Iterator
from contextlib import contextmanager

from sqlmodel import Session, select

from backend.core.ontology.provenance.properties import build_entity_property_provenance_values
from backend.core.ontology.registry.core import create_entity
from backend.core.ontology.registry.relationships import create_relationship
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_property_provenance import OntologyPropertyProvenance
from backend.models.knowledge.relationship_type_definitions import RelationshipTypeDefinition
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.ontology.entity_profiles.override_patch import PROFILE_EDIT_FIELDS
from backend.modules.ontology.entity_profiles.service import update_entity_profile_overrides
from backend.modules.ontology.geo.history_placement import place_entities_from_history
from backend.modules.ontology.graph_facts.projectors import (
    GRAPH_FACT_MANUAL_PROJECTOR_ID,
    GRAPH_FACT_REVIEW_STAGE_STATUSES,
)
from backend.modules.ontology.identifier_claims.manual_identifiers import (
    ManualIdentifier,
    record_manual_identifier_claims_for_entities,
)
from backend.modules.ontology.projection.contract import (
    REVIEW_STATUS_MANUAL_ASSERTED,
    ProjectionEnvelope,
    complete_projection_run,
    start_projection_run,
)
from backend.modules.ontology.timeseries.native_shadow import apply_native_shadows
from backend.modules.ontology.timeseries.observations import insert_entity_timeseries_observation
from backend.modules.projects.data_copy.snapshot import TemplateData
from backend.modules.projects.definition_copy.ids import IdMap

#: Trigger recorded on the projection runs and writes a template copy makes.
COPY_TRIGGER = "template_data_copy"


def copy_graph(
    session: Session,
    *,
    data: TemplateData,
    ids: IdMap,
    target: Project,
    actor_id: uuid.UUID | None,
) -> None:
    """Copy records, identifiers, profile edits, links, dated values and citations."""
    copies = _copy_entities(session, data=data, ids=ids, target=target, actor_id=actor_id)
    _copy_profiles(session, data=data, ids=ids, copies=copies, actor_id=actor_id)
    _copy_relationships(session, data=data, ids=ids, target=target, actor_id=actor_id)
    _copy_observations(session, data=data, ids=ids, copies=copies, actor_id=actor_id)
    _copy_citations(session, data=data, ids=ids, target=target, actor_id=actor_id)


@contextmanager
def _projection_run(
    session: Session, *, target: Project, kind: str, count: int, actor_id: uuid.UUID | None
) -> Iterator[ProjectionEnvelope]:
    """One manual-assertion run for every ``kind`` row the copy writes."""
    run_id = uuid.uuid4()
    run, envelope = start_projection_run(
        session,
        tenant_id=target.tenant_id,
        project_id=target.id,
        source_asset_kind=AssetKind.ENTITY,
        source_asset_id=run_id,
        trigger_kind=COPY_TRIGGER,
        projector_id=GRAPH_FACT_MANUAL_PROJECTOR_ID,
        write_scope=f"{GRAPH_FACT_MANUAL_PROJECTOR_ID}:{COPY_TRIGGER}:{kind}:{run_id}",
        actor_id=actor_id,
        review_status=REVIEW_STATUS_MANUAL_ASSERTED,
        metadata={"template_copy": kind},
        stage_statuses=GRAPH_FACT_REVIEW_STAGE_STATUSES,
    )
    yield envelope
    session.flush()
    complete_projection_run(session, run, metadata={kind: count})


def _copy_entities(
    session: Session,
    *,
    data: TemplateData,
    ids: IdMap,
    target: Project,
    actor_id: uuid.UUID | None,
) -> dict[uuid.UUID, Entity]:
    """Each copied record, by its template id."""
    if not data.entities:
        return {}
    identifiers: dict[uuid.UUID, list[ManualIdentifier]] = defaultdict(list)
    for claim in data.claims:
        if claim.entity_id is None:
            # The snapshot reads only the claims of copied records.
            raise LookupError(f"Identifier claim {claim.id} names no record.")
        identifiers[claim.entity_id].append(
            ManualIdentifier(
                namespace_name=claim.namespace_name,
                raw_value=claim.raw_value,
                normalized_value=claim.normalized_value,
            )
        )
    copied_ids = {str(source): str(copy) for source, copy in ids.created.items()}
    copies: dict[uuid.UUID, Entity] = {}
    with _projection_run(
        session, target=target, kind="entities", count=len(data.entities), actor_id=actor_id
    ) as envelope:
        for row in data.entities:
            entity = create_entity(
                session,
                target.id,
                row.entity_type,
                row.canonical_name,
                properties=ids.remap(row.properties or {}, where=f"Record {row.canonical_name!r}"),
                context=row.context_summary or "",
                projection_envelope=envelope,
                actor_id=actor_id,
                entity_id=ids.created[row.id],
            )
            # ``create_entity`` writes a first mention's aliases and sources;
            # carry the template's only where they differ, so most records
            # need no second write.
            aliases = list(row.aliases or [row.canonical_name])
            if aliases != entity.aliases:
                entity.aliases = aliases
            if row.mention_count != entity.mention_count:
                entity.mention_count = row.mention_count
            sources = [
                copied_ids[document_id]
                for document_id in row.source_documents or []
                if document_id in copied_ids
            ]
            if sources:
                entity.source_documents = sources
            copies[row.id] = entity
        record_manual_identifier_claims_for_entities(
            session,
            claims=[(copies[source_id], items) for source_id, items in identifiers.items()],
            projection_envelope=envelope,
        )
    return copies


def _copy_profiles(
    session: Session,
    *,
    data: TemplateData,
    ids: IdMap,
    copies: dict[uuid.UUID, Entity],
    actor_id: uuid.UUID | None,
) -> None:
    for profile in data.profiles:
        # Only the edited content is copied; the copy's owner makes this edit.
        edited = {
            key: value
            for key, value in (profile.user_overrides or {}).items()
            if key in PROFILE_EDIT_FIELDS
        }
        overrides = ids.remap(edited, where=f"Profile of {profile.display_name!r}")
        # The template's edit was authorized when it was made; the copy repeats it.
        update_entity_profile_overrides(
            session,
            copies[profile.entity_id],
            actor_id=actor_id,
            authority="system",
            display_name=overrides.get("display_name"),
            summary=overrides.get("summary"),
            aliases=overrides.get("aliases"),
            properties=overrides.get("properties"),
        )


def _copy_relationships(
    session: Session,
    *,
    data: TemplateData,
    ids: IdMap,
    target: Project,
    actor_id: uuid.UUID | None,
) -> None:
    if not data.relationships:
        return
    discriminators = {
        row.name: row.qualifier_discriminators
        for row in session.exec(
            select(RelationshipTypeDefinition).where(
                RelationshipTypeDefinition.project_id == target.id
            )
        ).all()
    }
    with _projection_run(
        session,
        target=target,
        kind="relationships",
        count=len(data.relationships),
        actor_id=actor_id,
    ) as envelope:
        for row in data.relationships:
            create_relationship(
                session,
                target.id,
                ids.created[row.from_entity_id],
                ids.created[row.to_entity_id],
                row.relationship_type,
                properties=ids.remap(row.properties or {}, where=f"Link {row.relationship_type!r}"),
                projection_envelope=envelope,
                valid_from=row.valid_from,
                valid_to=row.valid_to,
                qualifier_discriminators=discriminators.get(row.relationship_type),
            )


def _copy_observations(
    session: Session,
    *,
    data: TemplateData,
    ids: IdMap,
    copies: dict[uuid.UUID, Entity],
    actor_id: uuid.UUID | None,
) -> None:
    names_by_entity: dict[uuid.UUID, set[str]] = defaultdict(set)
    value_types: dict[tuple[uuid.UUID, str], str] = {}
    for row in data.observations:
        where = f"Dated {row.property_name!r}"
        insert_entity_timeseries_observation(
            session,
            entity=copies[row.entity_id],
            property_name=row.property_name,
            observed_at=row.observed_at,
            value=ids.remap(row.value, where=where),
            value_type=row.value_type,
            evidence=row.evidence,
            actor_id=actor_id,
            valid_from=row.valid_from,
            valid_to=row.valid_to,
            source_locator=ids.remap(row.source_locator, where=where)
            if row.source_locator
            else None,
            idempotency_key=f"{COPY_TRIGGER}:{row.id}",
            value_type_cache=value_types,
        )
        names_by_entity[row.entity_id].add(row.property_name)
    # The native value and map position follow the latest dated value; derive
    # them once per set of properties rather than once per observation.
    entities_by_names: dict[frozenset[str], list[Entity]] = defaultdict(list)
    for source_id, names in names_by_entity.items():
        entities_by_names[frozenset(names)].append(copies[source_id])
    for property_names, entities in entities_by_names.items():
        apply_native_shadows(session, entities, property_names=sorted(property_names))
        place_entities_from_history(session, entities, property_names=sorted(property_names))


def _copy_citations(
    session: Session,
    *,
    data: TemplateData,
    ids: IdMap,
    target: Project,
    actor_id: uuid.UUID | None,
) -> None:
    if not data.citations:
        return
    with _projection_run(
        session, target=target, kind="citations", count=len(data.citations), actor_id=actor_id
    ) as envelope:
        for row in data.citations:
            where = f"Citation of {row.property_name!r}"
            if row.entity_id is None or row.document_id is None:
                # The snapshot reads only record citations of a copied document.
                raise LookupError(f"{where} names no record or no document.")
            values = build_entity_property_provenance_values(
                project_id=target.id,
                entity_id=ids.created[row.entity_id],
                property_name=row.property_name,
                value=None,
                source_kind=AssetKind.DOCUMENT,
                source_id=ids.created[row.source_id],
                tenant_id=target.tenant_id,
                source_locator=ids.remap(row.source_locator or {}, where=where),
                document_id=ids.created[row.document_id],
                document_chunk_id=ids.created.get(row.document_chunk_id)
                if row.document_chunk_id
                else None,
                emitter={"kind": COPY_TRIGGER},
                confidence=row.confidence,
                projection_envelope=envelope,
                quote=row.quote,
                quote_verification=row.quote_verification if row.quote is not None else None,
            )
            # The citation is for the value the template cited, not a new one.
            values["value_fingerprint"] = row.value_fingerprint
            values["value_type"] = row.value_type
            session.add(OntologyPropertyProvenance(**values))


__all__ = ["COPY_TRIGGER", "copy_graph"]
