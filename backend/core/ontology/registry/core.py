"""
Entity registry operations: create, merge, update, query.

The registry is the "growing memory" -- each new document adds to it,
and entity resolution becomes more accurate as context accumulates.
"""

import logging
import uuid
from datetime import datetime, timezone

from sqlmodel import Session

from backend.core.ontology.branch_scope import current_project_branch_id
from backend.core.ontology.registry.common import (
    assert_tenant_compatible,
    entity_output_properties,
    require_project_envelope,
)
from backend.core.ontology.registry.mention_counts import record_mention
from backend.core.ontology.registry.property_merging import (
    merge_mention_properties,
)
from backend.core.ontology.registry.reserved_properties import (
    reject_reserved_properties,
)
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_entity_contributions import OntologyEntityContribution
from backend.modules.ontology.projection.contract import (
    ProjectionEnvelope,
    projection_column_values,
)

logger = logging.getLogger(__name__)


def create_entity(
    session: Session,
    project_id: uuid.UUID,
    entity_type: str,
    name: str,
    properties: dict | None = None,
    context: str = "",
    source_document_id: str = "",
    *,
    projection_envelope: ProjectionEnvelope | None = None,
    actor_id: uuid.UUID | None = None,
    record_creation: bool = True,
    entity_id: uuid.UUID | None = None,
) -> Entity:
    """Create a new entity in the registry.

    ``entity_id`` gives the record an id chosen up front, as a project copy
    does so references to the template's record name the copy.

    A record created here from inputs no source contribution holds (a manual
    create, an agent, an operation) writes a ``create`` ledger row with those
    inputs, so the entity is derivable from the ledger. Source projection
    passes ``record_creation=False``: its contribution row is the record.
    """
    reject_reserved_properties(properties)
    projection_envelope = require_project_envelope(projection_envelope, project_id)
    output_locator = {"properties": entity_output_properties(properties)}
    entity = Entity(
        id=entity_id or uuid.uuid4(),
        project_id=project_id,
        tenant_id=projection_envelope.tenant_id,
        entity_type=entity_type,
        # canonical_name is a max_length=512 column; bound untrusted names (e.g.
        # open-vocab LLM extraction) so an overlong name truncates here instead of
        # raising StringDataRightTruncation at commit. The full name is preserved
        # in the unbounded aliases array.
        canonical_name=name[:512],
        aliases=[name],
        properties=properties or {},
        mention_count=1,
        source_documents=[source_document_id] if source_document_id else [],
        context_summary=context,
        # Ambient managed-pipeline test-run sandbox scope; NULL on live work.
        project_branch_id=current_project_branch_id(),
        **projection_column_values(
            projection_envelope,
            output_locator=output_locator,
        ),
    )
    session.add(entity)
    session.flush()
    if current_project_branch_id() is not None:
        from backend.modules.project_branches.branches import record_branch_change

        record_branch_change(
            session,
            project_id=entity.project_id,
            tenant_id=entity.tenant_id,
            resource_kind="entity",
            resource_id=entity.id,
            display_name=entity.canonical_name,
            details={
                "entity_type": entity.entity_type,
                "source_asset_kind": entity.source_asset_kind,
                "source_asset_id": entity.source_asset_id,
            },
        )
    _sync_typed_property_values(session, entity)
    if record_creation:
        _record_creation(
            session,
            entity,
            projection_envelope,
            name,
            properties,
            context,
            source_document_id,
            actor_id,
        )
    logger.debug("Created entity: %s (%s) [%s]", name, entity_type, entity.id)
    return entity


def _record_creation(
    session: Session,
    entity: Entity,
    envelope: ProjectionEnvelope,
    name: str,
    properties: dict | None,
    context: str,
    source_document_id: str,
    actor_id: uuid.UUID | None,
) -> None:
    # Deferred import: backend.core must not import backend.modules at module
    # import time.
    from backend.modules.assets import AssetKind
    from backend.modules.ontology.entity_ledger.kinds import HUMAN_EDIT, OPERATION
    from backend.modules.ontology.entity_ledger.store import record_entity_creation

    record_entity_creation(
        session,
        entity,
        kind=OPERATION
        if envelope.source.asset_kind == AssetKind.ONTOLOGY_OPERATION
        else HUMAN_EDIT,
        name=name,
        properties=properties,
        context=context,
        source_document_id=source_document_id,
        actor_id=actor_id,
    )


def restore_entity_from_merge_snapshot(
    session: Session,
    *,
    entity_id: uuid.UUID,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    entity_type: str,
    canonical_name: str,
    aliases: list[str],
    properties: dict,
    mention_count: int,
    source_documents: list[str],
    context_summary: str,
    archived_at: datetime | None,
    source_asset_kind: str | None,
    source_asset_id: uuid.UUID | None,
    source_mapping_id: uuid.UUID | None,
    source_identity_key: str | None,
    source_materialization_id: uuid.UUID | None,
    projection_run_id: uuid.UUID | None,
    projector_id: str | None,
    write_scope: str | None,
) -> Entity:
    """Restore an exact entity row retired by the physical merge path.

    Reset is a reversal of an audited registry mutation, not a new semantic
    projection. Keeping the constructor here preserves the registry boundary
    while retaining the original entity ID and source lineage.
    """

    entity = Entity(
        id=entity_id,
        project_id=project_id,
        tenant_id=tenant_id,
        entity_type=entity_type,
        canonical_name=canonical_name,
        aliases=aliases,
        properties=properties,
        mention_count=mention_count,
        source_documents=source_documents,
        context_summary=context_summary,
        archived_at=archived_at,
        source_asset_kind=source_asset_kind,
        source_asset_id=source_asset_id,
        source_mapping_id=source_mapping_id,
        source_identity_key=source_identity_key,
        source_materialization_id=source_materialization_id,
        projection_run_id=projection_run_id,
        projector_id=projector_id,
        write_scope=write_scope,
        output_locator={"properties": sorted({"canonical_name", *properties})},
    )
    session.add(entity)
    session.flush()
    _sync_typed_property_values(session, entity)
    return entity


def _sync_typed_property_values(session: Session, entity: Entity) -> None:
    """Keep the typed filter index (ontology_property_values) derived from the
    JSONB display model at every registry write."""
    # Deferred import: backend.core must not import backend.modules at module
    # import time (same pattern as the merge helpers below).
    from backend.modules.ontology.property_values.service import (
        sync_entity_property_values,
    )

    sync_entity_property_values(session, entity)


def merge_entity(
    session: Session,
    entity: Entity,
    new_name: str,
    new_properties: dict | None = None,
    new_context: str = "",
    source_document_id: str = "",
    *,
    projection_envelope: ProjectionEnvelope | None = None,
    count_mention: bool = True,
    contribution: "OntologyEntityContribution | None" = None,
) -> Entity:
    """Merge a new mention into an existing entity.

    Returns the merged row, which inside a project branch is a working copy
    with a different id than ``entity``. Callers must use the return value.

    Given the source ``contribution`` the mention comes from, properties and
    context are folded from all of the entity's mentions in contribution order
    (``mention_fold``), so the earliest mention wins a conflict whatever order
    they arrive in. Without it (callers with no contribution) a mention is
    appended in arrival order.
    """
    # Deferred import: backend.core must not import backend.modules at module
    # import time.
    from backend.modules.ontology.operations.object_state import ensure_branch_entity

    # Same guard create_entity applies. Without it this path can AUTHOR a policy
    # rather than launder one: the loop below treats the reserved key like any
    # other, so on an entity that carries no policy yet it writes whatever the
    # caller supplied -- and the callers include extraction output, which a
    # document can talk an extractor into shaping. Policy authoring is a
    # capability-gated operation and does not travel inside a property bag.
    reject_reserved_properties(new_properties)

    entity = ensure_branch_entity(session, entity)
    projection_envelope = require_project_envelope(projection_envelope, entity.project_id)
    assert_tenant_compatible(entity.tenant_id, projection_envelope)
    if entity.tenant_id is None:
        entity.tenant_id = projection_envelope.tenant_id

    # Aliases, source documents and the mention count change in one atomic
    # statement on the row (see ``mention_counts``), as sorted sets, so the row
    # holds the same value whichever order the sources were processed in and
    # no concurrent writer's mention is lost.
    is_new_source_document = (
        bool(source_document_id) and source_document_id not in entity.source_documents
    )
    previous = None
    if new_properties:
        from backend.modules.ontology.operations.protected_values import effect_properties

        previous = effect_properties(session, entity, set(new_properties))
        if contribution is None:
            entity.properties = merge_mention_properties(previous, new_properties)
    if contribution is None and new_context and (not source_document_id or is_new_source_document):
        entity.context_summary = f"{entity.context_summary} | {new_context}"
    record_mention(
        session,
        entity,
        alias=new_name,
        document=source_document_id,
        count=count_mention,
    )
    if contribution is not None:
        # Deferred import: backend.core must not import backend.modules at
        # module import time.
        from backend.modules.ontology.entity_ledger.reconcile import reconcile_mentions

        reconcile_mentions(
            session,
            entity,
            contribution,
            previous,
            set(new_properties or {}),
            new_document=not source_document_id or is_new_source_document,
        )
    entity.archived_at = None
    entity.updated_at = datetime.now(timezone.utc)
    for key, value in projection_column_values(
        projection_envelope,
        output_locator={"properties": entity_output_properties(new_properties)},
    ).items():
        setattr(entity, key, value)
    session.add(entity)
    # Persist the JSONB change before rebuilding authorization assignments.
    # The database invalidation trigger removes stale rule-derived assignments
    # on UPDATE; synchronizing before this flush would have those fresh rows
    # deleted by the trigger later in the same transaction.
    session.flush()
    _sync_typed_property_values(session, entity)

    logger.debug(
        "Merged into entity %s: +alias '%s', now %d mentions",
        entity.canonical_name,
        new_name,
        entity.mention_count,
    )
    return entity
