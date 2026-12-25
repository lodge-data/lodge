"""Strict write-window cache for relationship contribution identifiers."""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from typing import Any

from sqlmodel import Session

from backend.modules.ontology.projection.contract import ProjectionEnvelope
from backend.modules.ontology.relationship_contributions.service import (
    relationship_contribution_ids_by_key,
)


class RelationshipContributionIdCache(dict[str, uuid.UUID]):
    """Hold only the contribution IDs needed by the current write window.

    Existing-row keys must be prefetched in one bounded query. New-entity keys
    must be declared explicitly. Any other lookup fails closed instead of
    quietly turning a missing prefetch into duplicate inserts or N+1 queries.
    """

    releases_windows = True

    def __init__(
        self,
        session: Session,
        *,
        tenant_id: uuid.UUID | None,
        project_id: uuid.UUID,
        projection_envelope: ProjectionEnvelope,
        scope_exists: bool,
    ) -> None:
        super().__init__()
        self._session = session
        self._tenant_id = tenant_id
        self._project_id = project_id
        self._projection_envelope = projection_envelope
        self._scope_exists = scope_exists
        self._expected_keys: set[str] = set()
        self._new_keys: set[str] = set()

    def prefetch(self, contribution_keys: Iterable[str]) -> None:
        if self._expected_keys or self._new_keys or self:
            raise RuntimeError("relationship contribution window was not released")
        self.prefetch_additional(contribution_keys)

    def prefetch_additional(self, contribution_keys: Iterable[str]) -> set[str]:
        added: set[str] = set()
        for contribution_key in contribution_keys:
            key = str(contribution_key)
            if key and key not in self._expected_keys and key not in self._new_keys:
                added.add(key)
        self._expected_keys.update(added)
        if self._scope_exists and added:
            super().update(
                relationship_contribution_ids_by_key(
                    self._session,
                    tenant_id=self._tenant_id,
                    project_id=self._project_id,
                    projection_envelope=self._projection_envelope,
                    contribution_keys=added,
                )
            )
        return added

    def release_keys(self, contribution_keys: Iterable[str]) -> None:
        for key in contribution_keys:
            super().pop(key, None)
            self._expected_keys.discard(key)
            self._new_keys.discard(key)

    def expect_new(self, contribution_key: str) -> None:
        key = str(contribution_key)
        if not key:
            raise ValueError("relationship contribution key must be nonempty")
        self._new_keys.add(key)

    def release_window(self) -> None:
        super().clear()
        self._expected_keys.clear()
        self._new_keys.clear()

    def __contains__(self, contribution_key: object) -> bool:
        self._require_expected(contribution_key)
        return super().__contains__(contribution_key)

    def get(self, contribution_key: str, default: Any = None) -> Any:
        self._require_expected(contribution_key)
        return super().get(contribution_key, default)

    def __setitem__(self, contribution_key: str, contribution_id: uuid.UUID) -> None:
        self._require_expected(contribution_key)
        super().__setitem__(contribution_key, contribution_id)
        # A run whose write scope was empty at startup creates the scope in its
        # first drained batch. Later windows must query that newly durable
        # scope or repeated aggregate/source rows would attempt duplicate keys.
        self._scope_exists = True

    def _require_expected(self, contribution_key: object) -> None:
        if not isinstance(contribution_key, str) or (
            contribution_key not in self._expected_keys and contribution_key not in self._new_keys
        ):
            raise RuntimeError(
                "relationship contribution key was neither prefetched nor declared new"
            )


__all__ = ["RelationshipContributionIdCache"]
