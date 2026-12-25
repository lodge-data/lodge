"""Relationship targets resolved by identifier claim, one write window at a time.

See ``tabular_mapping.identifier_relationships`` for what such a relationship
means. Each source window costs a fixed number of set-based queries however
many rows it holds: the claims of the window's distinct values in one namespace,
the survivors of their holders, which survivors are live, and the endpoints of
the values exactly one live entity holds. Nothing is read per row.

A target in another project is read on that project's Main, through its own
merges, and only as far as the people the run acts for may read it now
(``foreign_target_access``); an unreadable project matches nothing. A value
held by several live entities is ambiguous and never links, even when the
run may read only one of them.

An entry whose cells hold record ids (``source_record_entity_type``) reads each
record's claim first (``record_reference_window``); the records of another
project are read under the same per-run access rule as targets there.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlmodel import Session

from backend.core.ontology.owner_scope import owner_main_scope
from backend.modules.ontology.identity_resolution.types import (
    InvalidIdentityNamespaceError,
    _normalize_key,
    normalize_identifier_value,
)
from backend.modules.ontology.tabular_mapping.common import (
    _DirectTargetLookup,
    _EntityEndpointRef,
    _ResolvedRelationshipMapping,
)
from backend.modules.ontology.tabular_mapping.foreign_targets import (
    ensure_target_project_in_tenant,
    foreign_target_project,
)
from backend.modules.ontology.tabular_mapping.identifier_relationships import (
    identifier_target_namespace,
    source_record_project,
    source_record_type,
)
from backend.modules.ontology.tabular_mapping.materialization.foreign_target_access import (
    ForeignTargetAccess,
    ForeignTargetAccessCache,
)
from backend.modules.ontology.tabular_mapping.materialization.identifier_targets import (
    claim_holders,
    live_survivors_by_claim,
)
from backend.modules.ontology.tabular_mapping.materialization.record_reference_window import (
    ReferencedIdentifierWindow,
)
from backend.modules.ontology.tabular_mapping.materialization.target_entities import (
    _load_entity_endpoint_refs_by_id,
)
from backend.modules.ontology.tabular_mapping.materialization.target_errors import (
    RelationshipTargetResolutionError,
)

#: (namespace, target type, target project, referenced record type, its project).
WindowKey = tuple[str, str, uuid.UUID, str | None, uuid.UUID | None]

#: The reason when the people the run acts for cannot read the referenced records' project.
RECORD_PROJECT_NOT_READABLE = "referenced record project not readable"


class IdentifierTargetWindow:
    """Identifier targets for exactly one materialization write window."""

    releases_windows = True

    def __init__(
        self,
        session: Session,
        *,
        namespace: str,
        entity_type: str,
        project_id: uuid.UUID,
        tenant_id: uuid.UUID | None,
        readable_tuple_ids: frozenset[uuid.UUID] | None = None,
    ) -> None:
        self._session = session
        self._namespace = namespace
        self._entity_type = entity_type
        self._project_id = project_id
        self._tenant_id = tenant_id
        # A target of another project matches only what the run may read there.
        self._readable_tuple_ids = readable_tuple_ids
        self._targets: dict[tuple[Any, ...], _EntityEndpointRef | None] = {}
        self._holder_counts: dict[tuple[Any, ...], int] = {}

    def normalized_identity(self, identity: tuple[Any, ...]) -> tuple[Any, ...] | None:
        """The claim value one source cell names, normalized as claim writers store it."""

        if len(identity) != 1 or identity[0] in (None, ""):
            return None
        try:
            return (normalize_identifier_value(self._namespace, identity[0]),)
        except InvalidIdentityNamespaceError:
            return None

    def prefetch(self, identities: set[tuple[Any, ...]]) -> None:
        if self._targets:
            raise RelationshipTargetResolutionError("identifier target window was not released")
        values = {
            normalized[0]
            for identity in identities
            if (normalized := self.normalized_identity(identity)) is not None
        }
        if not values:
            return
        with owner_main_scope(self._project_id, self._session):
            holders = self._live_holders(values)
            single = {next(iter(ids)) for ids in holders.values() if len(ids) == 1}
            endpoints = _load_entity_endpoint_refs_by_id(
                self._session,
                entity_ids=single,
                tenant_id=self._tenant_id,
                project_id=self._project_id,
                readable_tuple_ids=self._readable_tuple_ids,
            )
        for value in values:
            ids = holders.get(value, set())
            self._holder_counts[(value,)] = len(ids)
            self._targets[(value,)] = endpoints.get(next(iter(ids))) if len(ids) == 1 else None

    def _live_holders(self, values: set[str]) -> dict[str, set[uuid.UUID]]:
        entity_type = _normalize_key(self._entity_type)
        claimed = claim_holders(
            self._session,
            claim_keys={(self._namespace, value) for value in values},
            project_id=self._project_id,
            tenant_id=self._tenant_id,
            entity_type=entity_type,
        )
        live = live_survivors_by_claim(
            self._session,
            claimed_by_key=claimed,
            project_id=self._project_id,
            tenant_id=self._tenant_id,
            entity_type=self._entity_type,
        )
        return {value: ids for (_namespace, value), ids in live.items()}

    def get(self, identity: tuple[Any, ...], default: Any = None) -> Any:
        normalized = self.normalized_identity(identity)
        if normalized is None:
            return default
        if normalized not in self._targets:
            raise RelationshipTargetResolutionError(
                "identifier target was not prefetched for this window"
            )
        return self._targets.get(normalized) or default

    def unresolved_reason(self, identity: tuple[Any, ...]) -> str:
        """Why a value of the current window links to nothing."""

        normalized = self.normalized_identity(identity)
        if normalized is None:
            return f"not a valid {self._namespace} value"
        holders = self._holder_counts.get(normalized, 0)
        if holders > 1:
            return (
                f"ambiguous: {holders} live {self._entity_type} records hold this {self._namespace}"
            )
        if holders == 1:
            return f"the {self._entity_type} holding this {self._namespace} is not readable"
        return f"no live {self._entity_type} holds this {self._namespace}"

    def __len__(self) -> int:
        return sum(endpoint is not None for endpoint in self._targets.values())

    def release_window(self) -> None:
        self._targets.clear()
        self._holder_counts.clear()


IdentifierWindow = IdentifierTargetWindow | ReferencedIdentifierWindow


def identifier_resolved_relationship(
    session: Session,
    *,
    relationship: dict[str, Any],
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    foreign_access: ForeignTargetAccessCache,
    windows: dict[WindowKey, IdentifierWindow],
) -> _ResolvedRelationshipMapping:
    """The resolver of one identifier relationship; entries with one target share a window."""

    namespace = identifier_target_namespace(relationship)
    if namespace is None:
        raise RelationshipTargetResolutionError("relationship does not name an identifier target")
    entity_type = str(relationship.get("target_entity_type") or "")
    foreign = foreign_target_project(relationship, project_id)
    access = None
    if foreign is not None:
        ensure_target_project_in_tenant(
            session,
            source_project_id=project_id,
            target_project_id=foreign,
            label="Identifier target",
        )
        access = foreign_access.get(foreign)
    target_project_id = foreign or project_id
    record_type = source_record_type(relationship)
    record_project_id = source_record_project(relationship, project_id)
    record_access: ForeignTargetAccess | None = None
    if record_type is not None and record_project_id != project_id:
        ensure_target_project_in_tenant(
            session,
            source_project_id=project_id,
            target_project_id=record_project_id,
            label="Referenced records",
        )
        record_access = foreign_access.get(record_project_id)
    lookup: _DirectTargetLookup
    if any(read is not None and not read.readable for read in (access, record_access)):
        # Matched against nothing: every target it names stays unresolved.
        lookup = {}
    else:
        key: WindowKey = (
            namespace,
            entity_type,
            target_project_id,
            record_type,
            record_project_id if record_type is not None else None,
        )
        window = windows.get(key)
        if window is None:
            window = _new_window(
                session,
                namespace=namespace,
                entity_type=entity_type,
                target_project_id=target_project_id,
                tenant_id=tenant_id,
                access=access,
                record_type=record_type,
                record_project_id=record_project_id,
                record_access=record_access,
            )
            windows[key] = window
        lookup = window
    return _ResolvedRelationshipMapping(
        relationship=relationship,
        target_mapping=None,
        target_entities_by_row_key={},
        direct_target_entities_by_identity=lookup,
        foreign_unresolved_reason=_withheld_reason(access, record_access),
    )


def _new_window(
    session: Session,
    *,
    namespace: str,
    entity_type: str,
    target_project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    access: ForeignTargetAccess | None,
    record_type: str | None,
    record_project_id: uuid.UUID,
    record_access: ForeignTargetAccess | None,
) -> IdentifierWindow:
    targets = IdentifierTargetWindow(
        session,
        namespace=namespace,
        entity_type=entity_type,
        project_id=target_project_id,
        tenant_id=tenant_id,
        readable_tuple_ids=access.tuple_ids if access is not None else None,
    )
    if record_type is None:
        return targets
    return ReferencedIdentifierWindow(
        session,
        targets=targets,
        namespace=namespace,
        record_type=record_type,
        record_project_id=record_project_id,
        tenant_id=tenant_id,
        readable_tuple_ids=record_access.tuple_ids if record_access is not None else None,
        # Reasons about the run's own records name them; another project's never.
        discloses_record_reasons=record_access is None,
    )


def _withheld_reason(
    access: ForeignTargetAccess | None, record_access: ForeignTargetAccess | None
) -> str | None:
    """The value-free reason reported when either project read is another project's."""

    if record_access is not None and not record_access.readable:
        return RECORD_PROJECT_NOT_READABLE
    if access is not None:
        return access.unresolved_reason
    if record_access is not None:
        return record_access.unresolved_reason
    return None


__all__ = [
    "RECORD_PROJECT_NOT_READABLE",
    "IdentifierTargetWindow",
    "IdentifierWindow",
    "identifier_resolved_relationship",
]
