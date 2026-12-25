"""Identifier claim extraction and materialization."""

from __future__ import annotations

import logging
import uuid
from collections.abc import Iterable
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import bindparam, text
from sqlmodel import Session, col, select

from backend.core.io.postgres_copy import copy_insert_mapping_rows
from backend.core.ontology.branch_scope import current_project_branch_id
from backend.models.base import utcnow
from backend.models.documents.documents import Document
from backend.models.knowledge.identity_resolution import EntityIdentifierClaim, IdentityNamespace
from backend.modules.assets import AssetKind
from backend.modules.events.bus import build_domain_event, publish_and_persist
from backend.modules.ontology.asset_contracts.types import (
    ENTITY_RESOLUTION_CONTRACT_WILDCARD,
)
from backend.modules.ontology.identity_resolution.claims import configured_properties, write_locks
from backend.modules.ontology.identity_resolution.claims.extraction import (
    default_allowed_namespaces_for_entity_type,
    extract_identifier_claims_from_properties,
    extract_identifier_claims_from_source_path,
)
from backend.modules.ontology.identity_resolution.claims.projection_lineage import (
    claim_projection_lineage,
    valid_projection_run_ids_for_project,
)
from backend.modules.ontology.identity_resolution.claims.set_based import (
    try_backfill_flat_configured_property_claims,
)
from backend.modules.ontology.identity_resolution.claims.source_rows import (
    ClaimBaseKey,
    ClaimFullKey,
    existing_claim_keys,
    iter_contribution_claim_sources,
    iter_entity_claim_sources,
)
from backend.modules.ontology.identity_resolution.contracts import seed_identity_namespaces
from backend.modules.ontology.identity_resolution.types import (
    DEFAULT_HARD_NAMESPACES_BY_TYPE,
    IDENTITY_NAMESPACE_CHANGED_EVENT,
    _normalize_key,
)

_GENERIC_PROPERTY_CLAIM_SOURCES = ("entity.properties", "entity.properties.embedded_identifier")
_CLAIM_INSERT_BATCH_SIZE = 10_000
configured_namespaces_for_backfill = configured_properties.configured_namespaces_for_backfill
acquire_identifier_claim_overlay_locks = write_locks.acquire_identifier_claim_overlay_locks
_CLAIM_INSERT_COLUMNS = (
    "id",
    "created_at",
    "updated_at",
    "tenant_id",
    "project_id",
    "project_branch_id",
    "entity_id",
    "entity_type_name",
    "namespace_id",
    "namespace_name",
    "raw_value",
    "normalized_value",
    "source_asset_kind",
    "source_asset_id",
    "source_locator",
    "source_materialization_id",
    "projection_run_id",
    "ontology_entity_contribution_id",
    "confidence",
    "validation_status",
    "metadata_json",
)

logger = logging.getLogger(__name__)


def backfill_identifier_claims_for_project(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    entity_type_name: str | None = None,
    configured_namespaces: Iterable[str] = (),
) -> int:
    """Materialize identifier claims from current entities and source contributions."""

    seed_identity_namespaces(session, tenant_id=tenant_id)
    namespace_stmt = select(IdentityNamespace).where(col(IdentityNamespace.active).is_(True))
    if tenant_id is None:
        namespace_stmt = namespace_stmt.where(col(IdentityNamespace.tenant_id).is_(None))
    else:
        namespace_stmt = namespace_stmt.where(
            (col(IdentityNamespace.tenant_id) == tenant_id)
            | (col(IdentityNamespace.tenant_id).is_(None))
        )
    namespaces: dict[str, IdentityNamespace] = {}
    for namespace in session.exec(namespace_stmt):
        current = namespaces.get(namespace.name)
        if current is None or (current.tenant_id is None and namespace.tenant_id is not None):
            namespaces[namespace.name] = namespace
    # The wildcard ('*') contract scopes every type; _normalize_key('*')
    # yields '' and would silently match zero entities.
    if entity_type_name == ENTITY_RESOLUTION_CONTRACT_WILDCARD:
        entity_type_name = None
    normalized_entity_type = _normalize_key(entity_type_name) if entity_type_name else None
    configured_namespaces = configured_namespaces_for_backfill(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        entity_type_name=entity_type_name,
        explicit_namespaces=configured_namespaces,
    )
    acquire_identifier_claim_overlay_locks(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        project_branch_id=current_project_branch_id(),
    )
    if (
        normalized_entity_type is not None
        and not configured_namespaces
        and not default_allowed_namespaces_for_entity_type(normalized_entity_type)
    ):
        # Neither property nor source-path extraction can emit a claim for this
        # concrete type. Large tabular types commonly have no identity
        # namespaces, so scanning every entity and contribution would only
        # deserialize JSON to produce an empty result.
        return 0
    revoked = _revoke_out_of_policy_property_claims(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        entity_type_name=normalized_entity_type,
    )
    set_based_result = (
        try_backfill_flat_configured_property_claims(
            session,
            tenant_id=tenant_id,
            project_id=project_id,
            entity_type_name=normalized_entity_type,
            configured_namespaces=configured_namespaces,
            namespaces=namespaces,
        )
        if normalized_entity_type is not None
        and not default_allowed_namespaces_for_entity_type(normalized_entity_type)
        else None
    )
    if set_based_result is not None:
        set_based_inserted, orphaned_projection_run_count = set_based_result
        logger.info(
            "Identifier claim backfill path=set_based inserted=%d project=%s",
            set_based_inserted,
            project_id,
        )
        if set_based_inserted or revoked:
            publish_and_persist(
                session,
                build_domain_event(
                    tenant_id=tenant_id,
                    verb=IDENTITY_NAMESPACE_CHANGED_EVENT,
                    project_id=project_id,
                    payload={
                        "claims_inserted": set_based_inserted,
                        "claims_revoked": revoked,
                    },
                ),
            )
        if orphaned_projection_run_count:
            logger.warning(
                "Materialized identifier claims without %d missing projection run(s) "
                "for project %s; original ids remain in claim metadata",
                orphaned_projection_run_count,
                project_id,
            )
        return set_based_inserted
    configured_properties.require_registered_configured_namespaces(
        configured_namespaces, registered_namespaces=namespaces
    )
    existing_base_keys, existing_full_keys = existing_claim_keys(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        entity_type_name=normalized_entity_type,
    )
    inserted = 0
    pending_claims: list[dict[str, Any]] = []
    project_branch_id = current_project_branch_id()
    document_source_path_cache: dict[uuid.UUID, str | None] = {}
    valid_projection_run_ids = valid_projection_run_ids_for_project(
        session,
        project_id=project_id,
    )
    orphaned_projection_run_ids: set[uuid.UUID] = set()

    for (
        entity_id,
        current_entity_type,
        properties,
        source_asset_kind,
        source_asset_id,
        source_locator,
        source_materialization_id,
        source_projection_run_id,
    ) in iter_entity_claim_sources(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        entity_type_name=normalized_entity_type,
    ):
        claims = extract_identifier_claims_from_properties(
            entity_type_name=current_entity_type,
            properties=properties,
            configured_namespaces=configured_namespaces,
        )
        claims.extend(
            extract_identifier_claims_from_source_path(
                entity_type_name=current_entity_type,
                source_path=_source_path_for_asset(
                    session,
                    source_asset_kind=source_asset_kind,
                    source_asset_id=source_asset_id,
                    document_source_path_cache=document_source_path_cache,
                ),
            )
        )
        for claim in claims:
            namespace = namespaces[claim.namespace_name]
            projection_run_id, metadata = claim_projection_lineage(
                source_projection_run_id,
                valid_projection_run_ids=valid_projection_run_ids,
                orphaned_projection_run_ids=orphaned_projection_run_ids,
                metadata={"source_path": claim.source_path, "source": claim.source},
            )
            added = _add_claim_if_missing(
                session,
                existing_base_keys=existing_base_keys,
                existing_full_keys=existing_full_keys,
                tenant_id=tenant_id,
                project_id=project_id,
                entity_id=entity_id,
                entity_type_name=current_entity_type,
                namespace=namespace,
                raw_value=claim.raw_value,
                normalized_value=claim.normalized_value,
                source_asset_kind=source_asset_kind,
                source_asset_id=source_asset_id,
                source_locator=source_locator,
                source_materialization_id=source_materialization_id,
                projection_run_id=projection_run_id,
                ontology_entity_contribution_id=None,
                metadata=metadata,
                pending_claims=pending_claims,
                project_branch_id=project_branch_id,
            )
            inserted += added
            _flush_claim_batch_if_full(session, pending_claims)

    for (
        canonical_entity_id,
        current_entity_type,
        entity_properties,
        source_asset_kind,
        source_asset_id,
        source_locator,
        source_materialization_id,
        source_projection_run_id,
        contribution_id,
    ) in iter_contribution_claim_sources(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        entity_type_name=normalized_entity_type,
    ):
        claims = extract_identifier_claims_from_properties(
            entity_type_name=current_entity_type,
            properties=entity_properties,
            configured_namespaces=configured_namespaces,
        )
        claims.extend(
            extract_identifier_claims_from_source_path(
                entity_type_name=current_entity_type,
                source_path=_source_path_for_asset(
                    session,
                    source_asset_kind=source_asset_kind,
                    source_asset_id=source_asset_id,
                    document_source_path_cache=document_source_path_cache,
                ),
            )
        )
        for claim in claims:
            namespace = namespaces[claim.namespace_name]
            projection_run_id, metadata = claim_projection_lineage(
                source_projection_run_id,
                valid_projection_run_ids=valid_projection_run_ids,
                orphaned_projection_run_ids=orphaned_projection_run_ids,
                metadata={
                    "source_path": claim.source_path,
                    "source": claim.source,
                },
            )
            added = _add_claim_if_missing(
                session,
                existing_base_keys=existing_base_keys,
                existing_full_keys=existing_full_keys,
                tenant_id=tenant_id,
                project_id=project_id,
                entity_id=canonical_entity_id,
                entity_type_name=current_entity_type,
                namespace=namespace,
                raw_value=claim.raw_value,
                normalized_value=claim.normalized_value,
                source_asset_kind=source_asset_kind,
                source_asset_id=source_asset_id,
                source_locator=source_locator,
                source_materialization_id=source_materialization_id,
                projection_run_id=projection_run_id,
                ontology_entity_contribution_id=contribution_id,
                metadata=metadata,
                pending_claims=pending_claims,
                project_branch_id=project_branch_id,
            )
            inserted += added
            _flush_claim_batch_if_full(session, pending_claims)
    _flush_claim_batch(session, pending_claims)
    if inserted or revoked:
        publish_and_persist(
            session,
            build_domain_event(
                tenant_id=tenant_id,
                verb=IDENTITY_NAMESPACE_CHANGED_EVENT,
                project_id=project_id,
                payload={"claims_inserted": inserted, "claims_revoked": revoked},
            ),
        )
    if orphaned_projection_run_ids:
        logger.warning(
            "Materialized identifier claims without %d missing projection run(s) "
            "for project %s; original ids remain in claim metadata",
            len(orphaned_projection_run_ids),
            project_id,
        )
    return inserted


def _revoke_out_of_policy_property_claims(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    entity_type_name: str | None,
) -> int:
    entity_types = (
        [entity_type_name] if entity_type_name else sorted(DEFAULT_HARD_NAMESPACES_BY_TYPE)
    )
    revoked = 0
    revoked_at = datetime.now(timezone.utc)
    for current_type in entity_types:
        if current_type is None:
            continue
        allowed_namespaces = default_allowed_namespaces_for_entity_type(current_type)
        if not allowed_namespaces:
            continue
        stmt = text(
            """
            UPDATE entity_identifier_claims
               SET revoked_at = :revoked_at,
                   metadata_json = metadata_json || jsonb_build_object(
                       'revoked_reason', 'entity_type_namespace_policy',
                       'revoked_by_backfill', true
                   )
             WHERE project_id = :project_id
               AND entity_type_name = :entity_type_name
               AND revoked_at IS NULL
               AND metadata_json->>'source' IN :claim_sources
               AND namespace_name NOT IN :allowed_namespaces
               AND (
                    (:tenant_id IS NULL AND tenant_id IS NULL)
                    OR tenant_id = :tenant_id
               )
            """
        ).bindparams(
            bindparam("claim_sources", expanding=True),
            bindparam("allowed_namespaces", expanding=True),
        )
        result = session.execute(
            stmt,
            {
                "tenant_id": tenant_id,
                "project_id": project_id,
                "entity_type_name": current_type,
                "claim_sources": _GENERIC_PROPERTY_CLAIM_SOURCES,
                "allowed_namespaces": tuple(sorted(allowed_namespaces)),
                "revoked_at": revoked_at,
            },
        )
        revoked += int(getattr(result, "rowcount", 0) or 0)
    if revoked:
        session.flush()
    return revoked


def _add_claim_if_missing(
    session: Session,
    *,
    existing_base_keys: set[ClaimBaseKey],
    existing_full_keys: set[ClaimFullKey],
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    entity_id: uuid.UUID | None,
    entity_type_name: str,
    namespace: IdentityNamespace,
    raw_value: str,
    normalized_value: str,
    source_asset_kind: str | None,
    source_asset_id: uuid.UUID | None,
    source_locator: dict[str, Any] | None,
    source_materialization_id: uuid.UUID | None,
    projection_run_id: uuid.UUID | None,
    ontology_entity_contribution_id: uuid.UUID | None,
    metadata: dict[str, Any],
    pending_claims: list[dict[str, Any]],
    project_branch_id: uuid.UUID | None,
) -> int:
    base_key = (entity_id, namespace.name, normalized_value)
    full_key = (*base_key, ontology_entity_contribution_id)
    if ontology_entity_contribution_id is None and base_key in existing_base_keys:
        return 0
    if ontology_entity_contribution_id is not None and full_key in existing_full_keys:
        return 0
    timestamp = utcnow()
    pending_claims.append(
        {
            "id": uuid.uuid4(),
            "created_at": timestamp,
            "updated_at": timestamp,
            "tenant_id": tenant_id,
            "project_id": project_id,
            "project_branch_id": project_branch_id,
            "entity_id": entity_id,
            "entity_type_name": _normalize_key(entity_type_name),
            "namespace_id": namespace.id,
            "namespace_name": namespace.name,
            "raw_value": raw_value,
            "normalized_value": normalized_value,
            "source_asset_kind": source_asset_kind,
            "source_asset_id": source_asset_id,
            "source_locator": source_locator,
            "source_materialization_id": source_materialization_id,
            "projection_run_id": projection_run_id,
            "ontology_entity_contribution_id": ontology_entity_contribution_id,
            "confidence": 1.0,
            "validation_status": "valid",
            "metadata_json": metadata,
        }
    )
    existing_base_keys.add(base_key)
    existing_full_keys.add(full_key)
    return 1


def _flush_claim_batch_if_full(
    session: Session,
    pending_claims: list[dict[str, Any]],
) -> None:
    if len(pending_claims) >= _CLAIM_INSERT_BATCH_SIZE:
        _flush_claim_batch(session, pending_claims)


def _flush_claim_batch(session: Session, pending_claims: list[dict[str, Any]]) -> None:
    if not pending_claims:
        return
    copy_insert_mapping_rows(
        session,
        table_name=EntityIdentifierClaim.__tablename__,
        column_names=_CLAIM_INSERT_COLUMNS,
        rows=pending_claims,
        json_columns=("source_locator", "metadata_json"),
    )
    pending_claims.clear()


def _source_path_for_asset(
    session: Session,
    *,
    source_asset_kind: str | None,
    source_asset_id: uuid.UUID | None,
    document_source_path_cache: dict[uuid.UUID, str | None],
) -> str | None:
    if source_asset_id is None or str(source_asset_kind) != AssetKind.DOCUMENT.value:
        return None
    if source_asset_id not in document_source_path_cache:
        document = session.get(Document, source_asset_id)
        document_source_path_cache[source_asset_id] = document.source_path if document else None
    return document_source_path_cache[source_asset_id]
