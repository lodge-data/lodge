"""Bounded direct-relationship target resolution."""

from __future__ import annotations

import uuid
from typing import Any

from sqlmodel import Session

from backend.core.ontology.owner_scope import owner_main_scope
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.ontology.tabular_mapping.common import _EntityEndpointRef
from backend.modules.ontology.tabular_mapping.materialization.keys import _row_key
from backend.modules.ontology.tabular_mapping.materialization.target_entities import (
    _load_relationship_target_entities,
    _mapping_entity_type,
)
from backend.modules.ontology.tabular_mapping.materialization.target_errors import (
    RelationshipTargetResolutionError,
)
from backend.modules.ontology.tabular_mapping.materialization.target_identity_types import (
    coerce_target_identity,
)
from backend.modules.ontology.tabular_mapping.materialization.target_mapping_lookup import (
    target_mapping_version_ids,
)
from backend.modules.ontology.tabular_mapping.materialization.target_query import (
    relationship_target_endpoint_query,
    target_access_params,
    target_query_params,
)


class DirectTargetWindow:
    """Direct targets for exactly one materialization write window.

    PostgreSQL receives row keys as one array parameter, so each source window
    costs one indexed target query and no temporary-table DDL. Python retains
    at most the distinct identities in the current source window.
    """

    releases_windows = True

    def __init__(
        self,
        session: Session,
        *,
        target_mapping: TabularOntologyMapping,
        tenant_id: uuid.UUID | None,
        project_id: uuid.UUID,
        target_identity_columns: list[str],
        target_identity_types: dict[str, str] | None = None,
        target_mapping_ids: list[uuid.UUID] | None = None,
        readable_tuple_ids: frozenset[uuid.UUID] | None = None,
    ) -> None:
        self._session = session
        self._target_mapping = target_mapping
        # Every window resolves across the same version lineage; read it once.
        self._target_mapping_ids = (
            target_mapping_ids
            if target_mapping_ids is not None
            else target_mapping_version_ids(session, target_mapping)
        )
        self._tenant_id = tenant_id
        self._project_id = project_id
        self._target_identity_columns = target_identity_columns
        self._target_identity_types = target_identity_types or {}
        # A target of another project matches only what the run may read there.
        self._readable_tuple_ids = readable_tuple_ids
        self._targets: dict[tuple[Any, ...], _EntityEndpointRef | None] = {}

    def normalized_identity(self, identity: tuple[Any, ...]) -> tuple[Any, ...] | None:
        converted = coerce_target_identity(
            dict(zip(self._target_identity_columns, identity)), self._target_identity_types
        )
        return tuple(converted.values()) if converted is not None else None

    def row_key(self, identity: tuple[Any, ...]) -> str | None:
        converted = coerce_target_identity(
            dict(zip(self._target_identity_columns, identity)), self._target_identity_types
        )
        if converted is None:
            return None
        return _row_key(
            self._target_mapping.datatable_id,
            converted,
        )

    def prefetch(self, identities: set[tuple[Any, ...]]) -> None:
        if self._targets:
            raise RelationshipTargetResolutionError("direct target window was not released")
        identities = {
            normalized
            for identity in identities
            if (normalized := self.normalized_identity(identity)) is not None
        }
        if not identities:
            return
        identity_by_row_key = {
            key: identity for identity in identities if (key := self.row_key(identity)) is not None
        }
        endpoints = (
            self._load_postgresql(set(identity_by_row_key))
            if self._session.get_bind().dialect.name == "postgresql"
            else _load_relationship_target_entities(
                self._session,
                target_mapping=self._target_mapping,
                target_row_keys=set(identity_by_row_key),
                tenant_id=self._tenant_id,
                project_id=self._project_id,
                target_mapping_ids=self._target_mapping_ids,
                readable_tuple_ids=self._readable_tuple_ids,
            )
        )
        self._targets = {
            identity: endpoints.get(row_key) for row_key, identity in identity_by_row_key.items()
        }

    def get(self, identity: tuple[Any, ...], default: Any = None) -> Any:
        normalized = self.normalized_identity(identity)
        if normalized is None:
            return default
        if normalized not in self._targets:
            raise RelationshipTargetResolutionError(
                "direct target identity was not prefetched for this window"
            )
        return self._targets.get(normalized) or default

    def unresolved_reason(self, identity: tuple[Any, ...]) -> None:
        """A mapping target carries no reason: its rows simply have no such key."""

        return None

    def __len__(self) -> int:
        return sum(endpoint is not None for endpoint in self._targets.values())

    def release_window(self) -> None:
        self._targets.clear()

    def _load_postgresql(self, row_keys: set[str]) -> dict[str, _EntityEndpointRef]:
        # ``project_id`` is the project that owns the targets: the mapping's own, or
        # another project of the tenant. That project is read on its Main with its
        # own active revision, so a merge there redirects the target (rules 3 and 6).
        with owner_main_scope(self._project_id, self._session):
            rows = self._session.execute(
                relationship_target_endpoint_query(
                    tenant_id=self._tenant_id, readable_tuple_ids=self._readable_tuple_ids
                ),
                {
                    "datatable_id": self._target_mapping.datatable_id,
                    "mapping_ids": [str(mapping_id) for mapping_id in self._target_mapping_ids],
                    "project_id": self._project_id,
                    "entity_type": _mapping_entity_type(self._target_mapping),
                    "row_keys": list(row_keys),
                    "tenant_id": self._tenant_id,
                    **target_query_params(self._session, project_id=self._project_id),
                    **target_access_params(self._readable_tuple_ids),
                },
            ).all()
        return {
            row_key: _EntityEndpointRef(
                id=entity_id,
                project_id=row_project_id,
                tenant_id=row_tenant_id,
            )
            for row_key, entity_id, row_project_id, row_tenant_id in rows
            if row_key is not None and entity_id is not None
        }


__all__ = ["DirectTargetWindow"]
