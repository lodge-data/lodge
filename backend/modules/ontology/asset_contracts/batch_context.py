"""Per-request preloaded state for compiling many ontology contracts.

``compile_ontology_contract`` issues a handful of queries per asset. That is
fine on the sensor/event path (one asset per call) but multiplies into
thousands of sequential statements when an admin surface compiles a contract
for every asset in a project. ``OntologyContractBatchContext.load`` runs the
same lookups once per request (5 bounded queries plus the active-agent check)
and answers every per-asset question from memory with the exact selection
semantics of the per-asset queries it replaces.

Scope contract: the context only knows about the documents/datatables it was
loaded with. Compiling an asset outside those sets behaves like the asset row
being absent (the same contract the per-asset path produces for a missing,
archived, or deleted asset).
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy import or_
from sqlmodel import Session, col, select

from backend.models.documents.documents import Document
from backend.models.knowledge.entity_type_definitions import (
    STRATUM_OPERATIONAL,
    EntityTypeDefinition,
)
from backend.models.knowledge.ontology_projection_policies import OntologyProjectionPolicy
from backend.models.knowledge.relationship_type_definitions import (
    ENTITY_TYPE_WILDCARD,
    RelationshipTypeDefinition,
)
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.ontology.asset_contracts.resolution import (
    _resolution_contracts_for_project,
)
from backend.modules.ontology.asset_contracts.types import (
    EffectiveEntityResolutionContract,
)
from backend.modules.ontology.asset_contracts.utils import (
    _is_deactivated_unreadable_mapping,
    _project_tenant_filter,
    _tenant_filter,
)


@dataclass(frozen=True)
class OntologyContractBatchContext:
    """Preloaded per-request inputs for ``compile_ontology_contract``."""

    tenant_id: uuid.UUID | None
    project_id: uuid.UUID | None
    has_active_agent: bool
    _policy_rows: tuple[OntologyProjectionPolicy, ...]
    _project_resolution_contracts: dict[str, EffectiveEntityResolutionContract]
    _relationship_type_rows: tuple[RelationshipTypeDefinition, ...]
    _operational_entity_type_names: frozenset[str]
    _active_mappings_by_datatable: dict[uuid.UUID, tuple[TabularOntologyMapping, ...]]
    _inactive_mappings_by_datatable: dict[uuid.UUID, tuple[TabularOntologyMapping, ...]]
    _documents_by_id: dict[uuid.UUID, Document]
    _datatables_by_id: dict[uuid.UUID, DataTable]

    @classmethod
    def load(
        cls,
        session: Session,
        *,
        tenant_id: uuid.UUID | None,
        project_id: uuid.UUID | None,
        documents: Sequence[Document] = (),
        datatables: Sequence[DataTable] = (),
        active_mappings: Sequence[TabularOntologyMapping] | None = None,
    ) -> OntologyContractBatchContext:
        """Preload every compile input for the given assets.

        ``documents``/``datatables`` must already be scoped exactly like the
        per-asset compilers expect (documents non-archived and non-deleted).
        ``active_mappings`` lets a caller that already fetched the project's
        active tabular mappings avoid the extra query; when omitted they are
        loaded here with the compiler's own filters.
        """

        datatable_ids = [table.id for table in datatables]
        if active_mappings is None:
            active_mappings = _load_active_mappings(
                session,
                tenant_id=tenant_id,
                project_id=project_id,
                datatable_ids=datatable_ids,
            )
        import backend.modules.ontology.asset_contracts.service as contract_surface

        return cls(
            tenant_id=tenant_id,
            project_id=project_id,
            has_active_agent=bool(contract_surface.has_active_agent(session)),
            _policy_rows=_load_policy_rows(session, tenant_id=tenant_id, project_id=project_id),
            _project_resolution_contracts=_resolution_contracts_for_project(
                session, tenant_id=tenant_id, project_id=project_id
            ),
            _relationship_type_rows=_load_relationship_type_rows(
                session, tenant_id=tenant_id, project_id=project_id
            ),
            _operational_entity_type_names=_load_operational_entity_type_names(
                session, tenant_id=tenant_id, project_id=project_id
            ),
            _active_mappings_by_datatable=_group_mappings_by_datatable(active_mappings),
            _inactive_mappings_by_datatable=_group_mappings_by_datatable(
                _load_inactive_mappings(
                    session,
                    tenant_id=tenant_id,
                    project_id=project_id,
                    datatable_ids=datatable_ids,
                )
            ),
            _documents_by_id={document.id: document for document in documents},
            _datatables_by_id={table.id: table for table in datatables},
        )

    # -- per-asset lookups ---------------------------------------------------

    def document(self, document_id: uuid.UUID) -> Document | None:
        return self._documents_by_id.get(document_id)

    def datatable(self, datatable_id: uuid.UUID) -> DataTable | None:
        return self._datatables_by_id.get(datatable_id)

    def active_mappings_for_datatable(
        self, datatable_id: uuid.UUID
    ) -> list[TabularOntologyMapping]:
        return list(self._active_mappings_by_datatable.get(datatable_id, ()))

    def latest_unreadable_inactive_mapping(
        self, datatable_id: uuid.UUID
    ) -> TabularOntologyMapping | None:
        for mapping in self._inactive_mappings_by_datatable.get(datatable_id, ()):
            if _is_deactivated_unreadable_mapping(mapping):
                return mapping
        return None

    def policy_row(
        self,
        *,
        source_asset_kind: str,
        source_asset_id: uuid.UUID,
        target_asset_key: str,
    ) -> OntologyProjectionPolicy | None:
        """In-memory replica of ``resolve_projection_policy`` row selection.

        Precedence (most specific wins): asset-specific rows before
        kind-scoped rows before project-scoped rows before scope-free rows,
        then newest ``updated_at`` and highest ``id`` — the exact ORDER BY of
        the per-asset query.
        """

        candidates = [
            row
            for row in self._policy_rows
            if row.target_asset_key == target_asset_key
            and (row.source_asset_kind is None or row.source_asset_kind == source_asset_kind)
            and (row.source_asset_id is None or row.source_asset_id == source_asset_id)
        ]
        if not candidates:
            return None
        candidates.sort(key=lambda row: (row.updated_at, row.id.int), reverse=True)
        candidates.sort(
            key=lambda row: (
                row.source_asset_id is None,
                row.source_asset_kind is None,
                row.project_id is None,
            )
        )
        return candidates[0]

    def resolution_contracts_for_project(self) -> dict[str, EffectiveEntityResolutionContract]:
        return dict(self._project_resolution_contracts)

    def operational_entity_types(self, entity_types: tuple[str, ...]) -> frozenset[str]:
        return self._operational_entity_type_names.intersection(entity_types)

    def resolution_contracts_for_entity_types(
        self, entity_types: tuple[str, ...]
    ) -> dict[str, EffectiveEntityResolutionContract]:
        """In-memory replica of ``_resolution_contracts_for_entity_types``.

        Lookups are keyed by the normalized (stripped, lowercased) type name,
        exactly like ``resolve_entity_resolution_contract``; results keep the
        caller's original spelling as key, exactly like the per-type path.
        """

        if self.project_id is None:
            return {}
        contracts: dict[str, EffectiveEntityResolutionContract] = {}
        for entity_type in entity_types:
            normalized = str(entity_type or "").strip().lower()
            if not normalized:
                continue
            contract = self._project_resolution_contracts.get(normalized)
            if contract is not None:
                contracts[entity_type] = contract
        return contracts

    def enabled_relationship_type_ids_for_entities(
        self,
        *,
        entity_types: tuple[str, ...],
        relationship_types: tuple[str, ...] = (),
    ) -> tuple[uuid.UUID, ...]:
        """In-memory replica of ``_enabled_relationship_type_ids_for_entities``.

        Preloaded rows keep the database's (name, id) ordering, so filtering
        preserves the exact output order of the per-asset query.
        """

        if not entity_types:
            return ()
        normalized_entity_types = {
            value
            for entity_type in entity_types
            if (value := str(entity_type or "").strip().lower())
        }
        wildcard_requested = ENTITY_TYPE_WILDCARD in normalized_entity_types
        candidate_entity_types = normalized_entity_types | {ENTITY_TYPE_WILDCARD}
        ids: list[uuid.UUID] = []
        for row in self._relationship_type_rows:
            if relationship_types and row.name not in relationship_types:
                continue
            if not wildcard_requested and not (
                row.from_entity_type in candidate_entity_types
                or row.to_entity_type in candidate_entity_types
            ):
                continue
            ids.append(row.id)
        return tuple(ids)


def _load_policy_rows(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID | None,
) -> tuple[OntologyProjectionPolicy, ...]:
    stmt = select(OntologyProjectionPolicy)
    if tenant_id is None:
        stmt = stmt.where(col(OntologyProjectionPolicy.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(OntologyProjectionPolicy.tenant_id) == tenant_id)
    if project_id is None:
        stmt = stmt.where(col(OntologyProjectionPolicy.project_id).is_(None))
    else:
        stmt = stmt.where(
            or_(
                col(OntologyProjectionPolicy.project_id).is_(None),
                col(OntologyProjectionPolicy.project_id) == project_id,
            )
        )
    return tuple(session.scalars(stmt).all())


def _load_operational_entity_type_names(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID | None,
) -> frozenset[str]:
    if project_id is None:
        return frozenset()
    stmt = select(EntityTypeDefinition.name).where(
        col(EntityTypeDefinition.project_id) == project_id,
        col(EntityTypeDefinition.stratum) == STRATUM_OPERATIONAL,
        col(EntityTypeDefinition.deprecated_at).is_(None),
    )
    return frozenset(session.exec(_tenant_filter(stmt, EntityTypeDefinition, tenant_id)))


def _load_relationship_type_rows(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID | None,
) -> tuple[RelationshipTypeDefinition, ...]:
    if project_id is None:
        return ()
    stmt = (
        select(RelationshipTypeDefinition)
        .where(col(RelationshipTypeDefinition.project_id) == project_id)
        .where(col(RelationshipTypeDefinition.inference_enabled).is_(True))
        .where(col(RelationshipTypeDefinition.deprecated_at).is_(None))
        .order_by(col(RelationshipTypeDefinition.name), col(RelationshipTypeDefinition.id))
    )
    stmt = _tenant_filter(stmt, RelationshipTypeDefinition, tenant_id)
    return tuple(session.scalars(stmt).all())


def _load_active_mappings(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID | None,
    datatable_ids: Sequence[uuid.UUID],
) -> list[TabularOntologyMapping]:
    if not datatable_ids:
        return []
    stmt = (
        select(TabularOntologyMapping)
        .where(col(TabularOntologyMapping.datatable_id).in_(datatable_ids))
        .where(TabularOntologyMapping.status == "active")
    )
    if project_id is not None:
        stmt = stmt.where(TabularOntologyMapping.project_id == project_id)
    stmt = _project_tenant_filter(stmt, TabularOntologyMapping, tenant_id)
    return list(session.scalars(stmt).all())


def _load_inactive_mappings(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID | None,
    datatable_ids: Sequence[uuid.UUID],
) -> list[TabularOntologyMapping]:
    if not datatable_ids:
        return []
    stmt = (
        select(TabularOntologyMapping)
        .where(col(TabularOntologyMapping.datatable_id).in_(datatable_ids))
        .where(TabularOntologyMapping.status != "active")
    )
    if project_id is not None:
        stmt = stmt.where(TabularOntologyMapping.project_id == project_id)
    stmt = _project_tenant_filter(stmt, TabularOntologyMapping, tenant_id)
    return list(session.scalars(stmt).all())


def _group_mappings_by_datatable(
    mappings: Sequence[TabularOntologyMapping],
) -> dict[uuid.UUID, tuple[TabularOntologyMapping, ...]]:
    """Group by datatable in the per-asset queries' (version DESC, id ASC) order."""

    ordered = sorted(mappings, key=lambda mapping: (-mapping.version, mapping.id.int))
    grouped: dict[uuid.UUID, list[TabularOntologyMapping]] = {}
    for mapping in ordered:
        grouped.setdefault(mapping.datatable_id, []).append(mapping)
    return {datatable_id: tuple(rows) for datatable_id, rows in grouped.items()}


__all__ = ["OntologyContractBatchContext"]
